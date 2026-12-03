# 饮食重样与熟店 · 开发规格

- 状态：已冻结；本规格是提案的实现说明，按本规格实现；基线提交 `ff0fc27b`
- 提案：[饮食重样与熟店：按人设给出吃腻与吃顺口的体感](PROPOSAL.md)（全部裁决与两处细节都已定，本规格不改动其中任何一条）
- 关联议题：[Issue #21 饮食重复偏好与感官疲劳建模](https://github.com/HoldThatThgt/WorldMock/issues/21)
- 相关模块设计：[交换引擎](../../design/02-exchange-engine.md)、[模拟引擎](../../design/04-simulation-engine.md)、[记录引擎](../../design/05-recording-engine.md)、[人物](../../design/06-agent.md)、[配置](../../design/08-configuration.md)、[状态与序列化](../../design/09-io-formats.md)

对人物来说，变化是这样的：他从第一天起就在人设层读到自己是哪类吃客，同一样东西多快吃腻、多快吃顺口各是一句话；不用等到饿，环境层就一直列着最近吃腻的和常吃顺口的名称；搜一次午饭，食品、零食、饮料和食材包那几行可能写着「刚吃过有点腻」「这家店最近吃得多」「常吃顺口」或「尚未尝过」，饮料写「喝」；收到一份、在地点吃完一顿，那一句末尾可能接「，连着吃有些腻了」「，这家店连着吃有些腻了」或「，还是吃惯的老味道」，这半句随今天条目进零点日记和之后的「近三天」。吃到腻的那一份让放松需要略涨，吃到顺口的那一份略降。吃不吃、换不换、怎么评价这家店，仍由他自己定：引擎不拒绝任何一次下单，不少给热量，不替他写看法。他搜索时，候选不再从最便宜的排起，可下单的在前，其余每次搜索各自打散。

```mermaid
flowchart TD
    Persona["人物声明 tastes：repeat_fatigue、familiar_attachment（四档，必填）"] --> Settle
    KitReceipt["收到重置食材包状态的商品：kit_resets 记下商品与时刻"] --> KitStart["开始凭食材包状态的事：抄进活动的 kit"]
    Receipt["收货：食品、零食、饮料（到店、外卖、驿站取件、即时到账）"] --> Own["先结算这一份原有的效果，到店与外卖再抽品质"]
    KitStart --> Meal["做完写了 completion_effects.food 的地点内容（供餐的事）"]
    Meal --> Own
    Own --> Settle["settle_portion：按吃之前的存量定胃口结论 → 放松需要那一笔 → 写口味表"]
    Settle --> Table["AgentState.taste_table：goods、contents、stores 三类行"]
    Settle --> Event["goods_received.palate、completion_effects.palate、分录 palate:verdict"]
    Table -->|"观察时只读换算"| Env["环境层 palate：fatigued、familiar"]
    Order["search_goods 候选：可下单的在前，组内按 search-order:{action_id}:{goods_id} 打散"] --> Rows
    Table -->|"搜索或咨询完结那一秒只读换算"| Rows["交还人物的商品行与卡片：palate 短语"]
    Event --> Half["收货品质行与做完那一行末尾的半句"]
    Half --> Entries["今天条目 → 零点日回顾 → 近三天"]
    Event --> Export["导出收货行与完成效果证据，认证查出现性、相等与形状"]
```

规格按行为分章：口味规则与口味表；写入点（收货、供餐的事与存下来的食材包）；人物看到什么；搜索候选次序；人物声明、版本、记录与导出；设计文档改动。之后是各实现轨道共同依赖的接口约定、改动文件清单、实施分轨、验收、范围外，以及无人值守时采用的决定。规格里出现的英文名字（字段、模块、函数、事件键、常数）一个概念只有一个名字，各章与各轨道都用同一个。

## 口味规则与口味表

本章定下口味规则在代码里的唯一出处、口味表在人物状态里的形状与序列化、读写口味表的模块 `simulation_engine/body/palate.py`（写一侧 `settle_portion`，读一侧 `stocks_at`、`palate_lists`、`goods_palate`），以及吃腻、吃顺口对放松需要的那一笔。收货结算与做完供餐的事怎样调用写一侧见「写入点」；环境层清单、结果行短语与半句怎样写成文字见「人物看到什么」；事件证据与导出认证见「人物声明、版本、记录与导出」。

本章不产生人物看到的任何文字。结论只以代码交出：一行此刻的感觉是 `fatigued`、`familiar` 或 `None`；一份的胃口结论是 `fatigued`、`store_fatigued`、`familiar` 或 `None`；交还人物的商品行另有 `untried`。这些代码怎样写成中文，归「人物看到什么」。

```mermaid
flowchart LR
    Constants["definitions/constants.py<br/>全部口味数值"] --> Rules["commerce/taste.py<br/>换算、一份的结算、两条线、结论、放松一笔"]
    Types["definitions/types.py<br/>ReliefLevel、FOOD_GOODS_CATEGORIES、TasteFeeling、PalateVerdict"] --> Rules
    Table["state/world/agent.py<br/>TasteRow、TasteTable、AgentState.taste_table"] --> Palate
    Rules --> Palate["simulation_engine/body/palate.py<br/>stocks_at、settle_portion、palate_lists、goods_palate"]
    Palate -->|"写：吃下一份的那一秒"| Writers["收货结算、做完供餐的事"]
    Palate -->|"只读换算"| Readers["环境层清单、搜索行与卡片的结论"]
```

### 规则的唯一出处

#### 常数

[`exchange_engine/definitions/constants.py`](../../../src/worldmock/exchange_engine/definitions/constants.py) 是全部口味数值在代码里的唯一出处（基础模块，受规则版本约束）。在 `GOODS_RELAXATION_RELIEF` 之后追加：

```python
#: 厌倦存量的半衰期（秒）：36 小时。
TASTE_FATIGUE_HALF_LIFE_SECONDS = 36 * 3600
#: 习惯存量的半衰期（秒）：21 天。
TASTE_HABIT_HALF_LIFE_SECONDS = 21 * 86400
#: 每份加的厌倦量 φ，按重样厌倦度的档位。
TASTE_FATIGUE_PER_PORTION = MappingProxyType({"none": 0.0, "low": 0.75, "medium": 1.4, "high": 2.2})
#: 每份加的习惯量 α，按熟店依恋度的档位。
TASTE_HABIT_PER_PORTION = MappingProxyType({"none": 0.0, "low": 0.15, "medium": 0.3, "high": 0.6})
#: 品质权重 w(q)。
TASTE_QUALITY_WEIGHTS = MappingProxyType({"好": 1.0, "中": 0.5, "坏": -2.0})
#: 没有品质的一份（快递取件、即时电子履约、供餐的事）按这一档计。
TASTE_UNRATED_QUALITY = "中"
#: 这样东西那一行（商品行或供餐的事那一行）的系数 c。
TASTE_ITEM_COEFFICIENT = 1.0
#: 卖出商铺那一行的系数 c。
TASTE_STORE_COEFFICIENT = 0.5
#: 腻线：厌倦存量达到它就是腻。
TASTE_FATIGUE_LINE = 1.0
#: 顺口线：不腻而且习惯存量达到它就是顺口。
TASTE_FAMILIAR_LINE = 1.0
#: 吃到腻（这样东西或这家店）的一份加的放松需要。
PALATE_FATIGUE_RELAXATION = 0.06
#: 吃到顺口的一份减的放松需要。
PALATE_FAMILIAR_RELAXATION = 0.05
```

两张档位表的键恰是四档 `ReliefLevel` 的四个值。同一文件里 `RULES_VERSION` 由 8 升到 9（见「人物声明、版本、记录与导出」「版本逐项核对」）。

#### 类型

[`exchange_engine/definitions/types.py`](../../../src/worldmock/exchange_engine/definitions/types.py) 是基础模块，状态里的短语表、记录引擎的认证、提示 Schema、目录模型与人物声明都能从这里取同一组名字。在 `GoodsQuality` 之后追加四个名字，模块文档串改为「商品的固定品类、公开名称、收货品质与胃口结论，以及内容缓解与口味共用的四档档位」：

```python
#: 四档档位：内容的放松与社交缓解（目录内容行），以及人物声明口味里的重样厌倦度与熟店依恋度。
ReliefLevel = Literal["none", "low", "medium", "high"]

#: 饮食三类：收货写口味表、胃口短语与记忆层归饮食都按它判断。
FOOD_GOODS_CATEGORIES = frozenset({"meal", "snack", "drink"})

#: 口味表一行此刻的感觉：腻（厌倦存量达到腻线）、顺口（不腻而且习惯存量达到顺口线）。
TasteFeeling = Literal["fatigued", "familiar"]

#: 一份吃下去时的胃口结论：这样东西腻了、卖它的这家店腻了、这样东西吃顺口了。
PalateVerdict = Literal["fatigued", "store_fatigued", "familiar"]
```

`ReliefLevel` 原名原值从 [`resource_engine/catalog/models.py`](../../../src/worldmock/resource_engine/catalog/models.py) 第 31 行迁来，那里删掉定义、改为 `from worldmock.exchange_engine.definitions.types import GoodsCategory, ReliefLevel`（理由见「人物声明、版本、记录与导出」）。`FOOD_GOODS_CATEGORIES` 原值从 `simulation_engine/observation/memory/categories.py` 第 34 行迁来，那里删掉定义、改为从这里导入（记录引擎的认证也要读它，而记录引擎不能导入模拟引擎）。

同一次改动在 [`Catalog`](../../../src/worldmock/resource_engine/catalog/models.py) 的 `kit_states()` 之后加食材包商品的唯一定义，结果行短语（「人物看到什么」）与记忆层的饮食商品（`categories.category_book`）都用它，不再各自内联计算：

```python
    def kit_goods(self) -> frozenset[str]:
        """@brief 食材包商品：重置某个食材包状态的商品。"""
        return frozenset(goods_id for name in self.kit_states()
                         for goods_id in self.callback_states[name].reset_on_goods)
```

#### 纯函数

新模块 `exchange_engine/commerce/taste.py`。它只导入交换引擎自己的常数、类型与分录方向，只收发存量、档位与品质，不读世界、不抽随机数、不读墙钟，所以同样的输入永远得到同样的输出。

```python
"""@brief 口味规则：两个存量的只读换算、一份的结算、腻线与顺口线、一份的胃口结论与它对应的放松需要一笔。

纯函数，只收发存量、档位与品质，不读世界；数值只在 definitions/constants.py
（docs/design/02-exchange-engine.md「吃腻与吃顺口」）。
"""

from __future__ import annotations

from dataclasses import dataclass

from worldmock.exchange_engine.definitions.constants import (
    PALATE_FAMILIAR_RELAXATION, PALATE_FATIGUE_RELAXATION, TASTE_FAMILIAR_LINE, TASTE_FATIGUE_HALF_LIFE_SECONDS,
    TASTE_FATIGUE_LINE, TASTE_FATIGUE_PER_PORTION, TASTE_HABIT_HALF_LIFE_SECONDS, TASTE_HABIT_PER_PORTION,
    TASTE_QUALITY_WEIGHTS)
from worldmock.exchange_engine.definitions.types import GoodsQuality, PalateVerdict, ReliefLevel, TasteFeeling
from worldmock.exchange_engine.ledger.ledger_models import DRAIN_DIRECTION, SOURCE_DIRECTION

@dataclass(frozen=True, slots=True)
class TasteStocks:
    """@brief 口味表一行在某一刻的两个存量。"""

    #: 厌倦存量：衰减得快，表示最近吃得多。
    fatigue: float
    #: 习惯存量：衰减得慢，表示长期吃得熟。
    habit: float

def decayed_stocks(stocks: TasteStocks, elapsed_seconds: int) -> TasteStocks:
    """@brief 只读换算：过了 elapsed_seconds 秒之后的两个存量，各按自己的半衰期衰减。"""
    return TasteStocks(stocks.fatigue * 2 ** (-elapsed_seconds / TASTE_FATIGUE_HALF_LIFE_SECONDS),
                       stocks.habit * 2 ** (-elapsed_seconds / TASTE_HABIT_HALF_LIFE_SECONDS))

def fed_stocks(stocks: TasteStocks, coefficient: float, repeat_fatigue: ReliefLevel,
               familiar_attachment: ReliefLevel, quality: GoodsQuality) -> TasteStocks:
    """@brief 一份的结算：s 加 c·φ，h 加 c·α·w(q) 且不低于 0；stocks 是已换算到吃下这一秒的存量。"""
    return TasteStocks(stocks.fatigue + coefficient * TASTE_FATIGUE_PER_PORTION[repeat_fatigue],
                       max(0.0, stocks.habit + coefficient * TASTE_HABIT_PER_PORTION[familiar_attachment]
                           * TASTE_QUALITY_WEIGHTS[quality]))

def taste_feeling(stocks: TasteStocks) -> TasteFeeling | None:
    """@brief 两条线：厌倦存量达到腻线是腻；不腻而且习惯存量达到顺口线是顺口；其余为 None。"""
    if stocks.fatigue >= TASTE_FATIGUE_LINE:
        return "fatigued"
    if stocks.habit >= TASTE_FAMILIAR_LINE:
        return "familiar"
    return None

def palate_verdict(item: TasteStocks, store: TasteStocks | None, quality: GoodsQuality) -> PalateVerdict | None:
    """@brief 一份的胃口结论，按吃下之前的存量依次取第一个成立的：这样东西腻了、卖它的这家店腻了、
    这样东西顺口而且这份品质不是坏；store 为 None 表示这一份没有卖出商铺。"""
    feeling = taste_feeling(item)
    if feeling == "fatigued":
        return "fatigued"
    if store is not None and taste_feeling(store) == "fatigued":
        return "store_fatigued"
    if feeling == "familiar" and quality != "坏":
        return "familiar"
    return None

def palate_relaxation(verdict: PalateVerdict) -> tuple[str, float]:
    """@brief 结论对应放松需要的一笔：腻（这样东西或这家店）加、顺口减，数额固定；返回（分录方向，应得）。"""
    if verdict == "familiar":
        return DRAIN_DIRECTION, PALATE_FAMILIAR_RELAXATION
    return SOURCE_DIRECTION, PALATE_FATIGUE_RELAXATION
```

| 函数 | 规则 | 谁调用 |
| --- | --- | --- |
| `decayed_stocks(stocks, elapsed_seconds)` | 只读换算 s(t)、h(t)；经过 0 秒原样返回 | `palate.stocks_at` |
| `fed_stocks(stocks, coefficient, repeat_fatigue, familiar_attachment, quality)` | 一份的结算，`max(0, …)` 只作用在习惯存量 | `palate.settle_portion` |
| `taste_feeling(stocks)` | 两条线，等于 1 算过线，腻优先 | `palate_verdict`；`palate.palate_lists`、`palate.goods_palate` |
| `palate_verdict(item, store, quality)` | 一份的胃口结论 | `palate.settle_portion` |
| `palate_relaxation(verdict)` | 结论对应的方向与固定数额 | `palate.settle_portion` |

### 口味表的状态模型

[`state/world/agent.py`](../../../src/worldmock/state/world/agent.py) 在 `ContentProgress` 之后新增两个模型，`AgentState` 在 `lodging_stays` 之后依次新增 `kit_resets`（见「写入点」「存下来的食材包」）与下面的 `taste_table`：

```python
class TasteRow(FrozenModel):
    """@brief 口味表的一行：上次进食那一秒吃下之后的厌倦存量与习惯存量，以及上次进食时刻。"""

    #: 厌倦存量（上次进食那一秒吃下之后）。
    fatigue_stock: float = Field(ge=0, allow_inf_nan=False)
    #: 习惯存量（上次进食那一秒吃下之后），不低于 0。
    habit_stock: float = Field(ge=0, allow_inf_nan=False)
    #: 上次进食时刻（UTC 纪元秒）。
    last_eaten_at: int = Field(ge=0)

class TasteTable(FrozenModel):
    """@brief 口味表：吃过的每样商品、做过的每件没用食材包的供餐的事、买过吃食的每家店各一行；
    行只增不删，没有行就是尚未尝过（docs/design/02-exchange-engine.md「吃腻与吃顺口」）。"""

    #: 商品行：键是商品身份（收到的食品、零食、饮料，以及做饭用掉的食材包）。
    goods: dict[str, TasteRow] = Field(default_factory=dict)
    #: 供餐的事那一行：键是做完的那条地点内容的身份（系列是供餐的那一集）。
    contents: dict[str, TasteRow] = Field(default_factory=dict)
    #: 商铺行：键是实际卖出商铺的地点身份（到店与外卖）。
    stores: dict[str, TasteRow] = Field(default_factory=dict)
```

```python
    #: 口味表（docs/design/09-io-formats.md「世界、人物与活动」）。
    taste_table: TasteTable = Field(default_factory=TasteTable)
```

`FrozenModel` 拒绝未知字段、禁止字段重新绑定；行与表只整体替换，从不原地修改。新人物由 `world_setup._initial_agent` 构造时三个映射都为空，那里不用改。

| 行 | 映射与键 | 谁写、写什么 | 系数 | 品质 | 显示名称（读取时从冻结目录取，不存进行） |
| --- | --- | --- | --- | --- | --- |
| 商品行 | `goods[goods_id]` | 食品、零食、饮料的每份收货；做完供餐的事且这项活动存着有商品的所用食材包时，写那件食材包商品 | `TASTE_ITEM_COEFFICIENT` | 到店与外卖用抽到的品质，其余按 `TASTE_UNRATED_QUALITY` | `catalog.goods[goods_id].name`，例「牛肉面」「红烧肉配清炒豌豆尖一人份食材包」 |
| 供餐的事那一行 | `contents[content_id]` | 做完供餐的事、没用食材包（这项活动没有所用的食材包，或所用的是家里原有的食材）；键是做完的那条内容，系列是供餐的那一集 | `TASTE_ITEM_COEFFICIENT` | 按 `TASTE_UNRATED_QUALITY` | `catalog.contents[content_id].title`，例「吃晚饭」「做早餐」「和同事聚餐」 |
| 商铺行 | `stores[location_id]` | 到店与外卖的食品、零食、饮料收货，键是订单的实际卖出商铺 `store_id` | `TASTE_STORE_COEFFICIENT` | 这一份抽到的品质 | `catalog.locations[location_id].display_name`，分店带全角括号 |

三个映射分开放，商品、内容与地点的身份来自不同的目录文件，即使字面相同也是不同的行。食材包商品的类别是 `goods`，收到它不写口味表；它只在做完供餐的事时作为商品行出现，与收到的食品共用 `goods` 映射。

序列化走现有的 `model_dump(mode="json")` 与 `canonical_json`，浮点按 `repr` 写出、读回逐位相同。一位 `medium`/`medium` 的人在 1 月 1 日 08:00 做完早餐（没用食材包）、12:00 到店吃了一份品质好的牛肉面之后，人物状态 JSON 里多出：

```json
"taste_table": {
  "goods": {"beef-noodle": {"fatigue_stock": 1.4, "habit_stock": 0.3, "last_eaten_at": 1767268800}},
  "contents": {"home-breakfast": {"fatigue_stock": 1.4, "habit_stock": 0.15, "last_eaten_at": 1767254400}},
  "stores": {"yixin-noodle": {"fatigue_stock": 0.7, "habit_stock": 0.15, "last_eaten_at": 1767268800}}
}
```

形状约束全部在模型上：存量有限、不小于 0；时刻是不小于 0 的整数；未知字段拒绝。恢复检查点时由 `WorldState.model_validate` 按这些约束拒绝，不另加对照目录的键检查：恢复要求环境身份逐字节相同，键只可能来自同一份冻结目录，与 `content_progress` 的键同样处理。人设的两个档位不进世界状态，也不进运行清单。

### 读写口味表

新模块 `simulation_engine/body/palate.py` 是人物状态里的口味表与交换引擎规则之间唯一的接口：读者只经 `stocks_at`、`palate_lists`、`goods_palate`，写者只经 `settle_portion`。它导入 `configuration.inputs.models`（`Tastes`）、交换引擎的 `commerce.taste`、`definitions` 与 `ledger`、`resource_engine.catalog.models`（`Catalog`）、`state.observation.labels`（`PALATE_LIST_LIMIT`）与 `state.world.agent`；这些模块都不回指模拟引擎，收货、做完供餐的事、环境层与搜索完结在模块顶层导入它不成环，没有函数内导入，`DELAYED_IMPORTS` 不变。

```python
"""@brief 口味表的读写：只读换算一行到此刻；吃下一份时按这一份之前的存量定胃口结论、结算放松需要那一笔、再写行；
环境层的胃口清单与交还人物的商品行的胃口结论。

@note 规则与数值只在 exchange_engine/commerce/taste.py 与 definitions/constants.py
      （docs/design/02-exchange-engine.md「吃腻与吃顺口」）；本模块只把人物状态里的口味表与人设档位交给它们。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from worldmock.configuration.inputs.models import Tastes
from worldmock.exchange_engine.commerce.taste import (
    TasteStocks, decayed_stocks, fed_stocks, palate_relaxation, palate_verdict, taste_feeling)
from worldmock.exchange_engine.definitions.body_constants import RESOURCE_METAS
from worldmock.exchange_engine.definitions.constants import (
    TASTE_ITEM_COEFFICIENT, TASTE_STORE_COEFFICIENT, TASTE_UNRATED_QUALITY)
from worldmock.exchange_engine.definitions.types import FOOD_GOODS_CATEGORIES, GoodsQuality, PalateVerdict, ReliefLevel
from worldmock.exchange_engine.ledger.ledger import ResourceLedger
from worldmock.exchange_engine.ledger.ledger_models import SOURCE_DIRECTION, FlowEntry
from worldmock.resource_engine.catalog.models import Catalog
from worldmock.state.observation.labels import PALATE_LIST_LIMIT
from worldmock.state.world.agent import AgentState, BodyState, TasteRow, TasteTable

#: 胃口那一笔放松需要分录的原因。
PALATE_CAUSE = "palate:verdict"
#: 放松需要的资源元信息：这一笔只动它，到 1 或 0 为止取它的上下界。
_RELAXATION = RESOURCE_METAS["relaxation_need"]
#: 口味表里没有行（尚未尝过）时的两个存量。
_UNTASTED = TasteStocks(0.0, 0.0)

@dataclass(frozen=True, slots=True)
class Portion:
    """@brief 吃下去的一份：记在口味表哪一行、卖出商铺与品质。"""

    #: 这一份那一行所在的映射：商品行 "goods" 或供餐的事那一行 "contents"。
    kind: Literal["goods", "contents"]
    #: 那一行的键：商品身份或内容身份。
    key: str
    #: 实际卖出商铺的地点身份；驿站取件、即时到账与供餐的事为 None，不写商铺行。
    store_id: str | None
    #: 这一份的品质；驿站取件、即时到账与供餐的事为 None，按 TASTE_UNRATED_QUALITY 计。
    quality: GoodsQuality | None

@dataclass(frozen=True, slots=True)
class _Standing:
    """@brief 环境层清单的一个候选：显示名称与换算到此刻的两个存量。"""

    name: str
    stocks: TasteStocks

def stocks_at(row: TasteRow | None, now: int) -> TasteStocks:
    """@brief 只读换算：口味表一行在 now 这一刻的两个存量，不写回；没有行（尚未尝过）时两者都是 0。"""
    if row is None:
        return _UNTASTED
    return decayed_stocks(TasteStocks(row.fatigue_stock, row.habit_stock), now - row.last_eaten_at)

def settle_portion(agent: AgentState, tastes: Tastes, portion: Portion,
                   now: int) -> tuple[AgentState, dict | None, list[dict]]:
    """@brief 吃下一份：按吃之前的存量定结论，结算放松需要那一笔，再把这一份写进那样东西与卖出商铺两行。

    :param agent: 已结算这一份原有效果（热量、饮料缓解或完成效果）之后的人物。
    :param tastes: 这位人物声明的口味，读重样厌倦度与熟店依恋度两档。
    :param portion: 这一份记在哪一行、卖出商铺与品质。
    :param now: 吃下的这一秒（UTC 纪元秒），也是写下的行的上次进食时刻。
    :returns: （新人物，胃口结论证据或 None，零条或一条放松需要分录字典）。
    """
    table = agent.taste_table
    rows = getattr(table, portion.kind)
    item = stocks_at(rows.get(portion.key), now)
    store = None if portion.store_id is None else stocks_at(table.stores.get(portion.store_id), now)
    quality = TASTE_UNRATED_QUALITY if portion.quality is None else portion.quality
    verdict = palate_verdict(item, store, quality)
    body, evidence, flows = _settle_relaxation(agent.body, verdict, agent.agent_id, now)
    levels = (tastes.repeat_fatigue, tastes.familiar_attachment)
    update = {portion.kind: {**rows, portion.key: _fed_row(item, TASTE_ITEM_COEFFICIENT, levels, quality, now)}}
    if store is not None:
        update["stores"] = {**table.stores,
                            portion.store_id: _fed_row(store, TASTE_STORE_COEFFICIENT, levels, quality, now)}
    fed = agent.model_copy(update={"body": body, "taste_table": table.model_copy(update=update)}, deep=True)
    return fed, evidence, flows

def palate_lists(agent: AgentState, catalog: Catalog, now: int) -> dict[str, list[str]]:
    """@brief 环境层的胃口：最近吃腻的与常吃顺口的名称清单，各至多 PALATE_LIST_LIMIT 个；只读换算，不写口味表。"""
    rows = _standing_rows(agent.taste_table, catalog, now)
    fatigued = [row for row in rows if taste_feeling(row.stocks) == "fatigued"]
    familiar = [row for row in rows if taste_feeling(row.stocks) == "familiar"]
    return {"fatigued": _ranked(fatigued, lambda row: row.stocks.fatigue),
            "familiar": _ranked(familiar, lambda row: row.stocks.habit)}

def goods_palate(agent: AgentState, catalog: Catalog, row: Mapping[str, Any], now: int) -> str | None:
    """@brief 交还人物的一行商品的胃口结论（只读）：只判断食品、零食、饮料与食材包；依次取商品腻、这一行的店腻、
    商品顺口、口味表里没有这件商品，都不成立为 None。"""
    goods_id, store_id = row["goods_id"], row["store_id"]
    if row["category"] not in FOOD_GOODS_CATEGORIES and goods_id not in catalog.kit_goods():
        return None
    table = agent.taste_table
    feeling = taste_feeling(stocks_at(table.goods.get(goods_id), now))
    if feeling == "fatigued":
        return "fatigued"
    if store_id is not None and taste_feeling(stocks_at(table.stores.get(store_id), now)) == "fatigued":
        return "store_fatigued"
    if feeling == "familiar":
        return "familiar"
    return "untried" if goods_id not in table.goods else None

def _fed_row(before: TasteStocks, coefficient: float, levels: tuple[ReliefLevel, ReliefLevel],
             quality: GoodsQuality, now: int) -> TasteRow:
    """@brief 这一行加上这一份之后的新行，上次进食时刻是 now。"""
    fed = fed_stocks(before, coefficient, levels[0], levels[1], quality)
    return TasteRow(fatigue_stock=fed.fatigue, habit_stock=fed.habit, last_eaten_at=now)

def _settle_relaxation(body: BodyState, verdict: PalateVerdict | None, agent_id: int,
                       now: int) -> tuple[BodyState, dict | None, list[dict]]:
    """@brief 结论对应的放松需要一笔：腻加、顺口减，到 1 或 0 为止；实得为 0 时证据照写、没有分录。"""
    if verdict is None:
        return body, None, []
    direction, provided = palate_relaxation(verdict)
    need = body.relaxation_need
    room = _RELAXATION.bounds_max - need if direction == SOURCE_DIRECTION else need - _RELAXATION.bounds_min
    applied = min(provided, room)
    evidence = {"verdict": verdict, "provided": provided, "applied": applied}
    if not applied:
        return body, evidence, []
    owner = f"agent:{agent_id}"
    entry = FlowEntry(_RELAXATION.resource_id, owner, direction, applied, PALATE_CAUSE, now)
    settled = ResourceLedger([_RELAXATION]).apply([entry], {(_RELAXATION.resource_id, owner): need})
    changed = body.model_copy(update={"relaxation_need": settled[(_RELAXATION.resource_id, owner)]}, deep=True)
    flow = {"resource": entry.resource, "owner": owner, "direction": direction, "amount": applied,
            "cause": PALATE_CAUSE}
    return changed, evidence, [flow]

def _standing_rows(table: TasteTable, catalog: Catalog, now: int) -> list[_Standing]:
    """@brief 口味表全部行换算到此刻并取名称：依次商品行、供餐的事那一行、商铺行，每类按行键升序。"""
    rows = [_Standing(catalog.goods[key].name, stocks_at(row, now)) for key, row in sorted(table.goods.items())]
    rows += [_Standing(catalog.contents[key].title, stocks_at(row, now))
             for key, row in sorted(table.contents.items())]
    rows += [_Standing(catalog.locations[key].display_name, stocks_at(row, now))
             for key, row in sorted(table.stores.items())]
    return rows

def _ranked(rows: list[_Standing], stock: Callable[[_Standing], float]) -> list[str]:
    """@brief 按这张清单的存量从大到小、再按名称码点序排（稳定排序保留行类与行键的先后），取前 PALATE_LIST_LIMIT 个名称。"""
    ordered = sorted(rows, key=lambda row: (-stock(row), row.name))
    return [row.name for row in ordered[:PALATE_LIST_LIMIT]]
```

上面每一行都不超过 120 字符、每个函数不超过 50 行与 5 个参数；变异台账锚定的原文（「验收」的台账表）在所属函数里恰出现一次，实现时逐字照写、各占一个物理行。模块里没有模块级可变状态，`settle_portion` 只依赖传入的人物、人设口味、这一份与此刻，不读墙钟、不抽随机数。

| 函数 | 谁调用 | 读还是写 |
| --- | --- | --- |
| `stocks_at(row, now)` | `settle_portion`、`palate_lists`、`goods_palate`；测试 | 只读；口味表一行「换算到此刻」的唯一实现 |
| `settle_portion(agent, tastes, portion, now)` | 收货结算 `receipt._eat_portion`、做完供餐的事 `InteractivityRuntime.settle_completion` | 写：返回新人物，不改传入的人物 |
| `palate_lists(agent, catalog, now)` | 环境层 `environment_layer` | 只读 |
| `goods_palate(agent, catalog, row, now)` | 搜索与个人助手完结 `search_activity.answer_goods_rows` | 只读 |

`settle_portion` 的次序是固定的：

```mermaid
sequenceDiagram
    participant Caller as 收货结算或做完供餐的事
    participant Palate as settle_portion
    participant Rules as commerce/taste.py
    Caller->>Caller: 结算这一份原有的效果，身体写回人物
    Caller->>Palate: 人物、人设口味、这一份、此刻
    Palate->>Rules: 这样东西那一行与卖出商铺那一行换算到此刻（没有行按 0）
    Palate->>Rules: palate_verdict（吃之前的两行存量、这份品质）
    Palate->>Rules: palate_relaxation（结论）
    Palate->>Palate: 放松需要一笔：按到 1 或到 0 还剩的量取实得，记账
    Palate->>Rules: fed_stocks（两行各加这一份）
    Palate-->>Caller: 新人物、胃口结论证据、分录
```

胃口结论证据的形状：没有结论时是 `None`；有结论时恰为 `{"verdict": 结论, "provided": 0.06 或 0.05, "applied": 实得}`，`applied` 不大于 `provided`、不小于 0，到 1 或到 0 已无余量时是 `0.0`。分录在实得不为 0 时恰有一条，是字典 `{"resource": "relaxation_need", "owner": "agent:{agent_id}", "direction": "source" 或 "drain", "amount": 实得, "cause": "palate:verdict"}`，与收货、完成效果现有分录同一形状；它不经 `simulation_engine/body/body.py` 的模块级分录缓冲，也不调用 `body.apply_relaxation_change`，同一秒后面的共同结算不会把它卷走，原因也不会变成服务拒绝与不适脉冲共用的 `relaxation:event`。

两个调用方怎样把结果放进各自的事件，见「写入点」；对它们的约定只有下面几条：

| 约定 | 收货结算 | 做完供餐的事 |
| --- | --- | --- |
| 什么时候调用 | 食品、零食、饮料（`order.category in FOOD_GOODS_CATEGORIES`）的一份收货，在这一份的原有效果与品质之后、换世界与回调状态重置之前；已送达直接返回的分支不调用 | 做完一件 `completion_effects.food` 非空的地点内容，在 `settle_completion_effects` 之后 |
| `Portion` | `Portion(kind="goods", key=订单商品身份, store_id=订单 store_id, quality=抽到的品质)`；驿站取件与即时到账的 `store_id` 与 `quality` 都是 `None` | 活动存着有商品的所用食材包时 `Portion(kind="goods", key=食材包商品身份, store_id=None, quality=None)`，否则 `Portion(kind="contents", key=做完的内容身份, store_id=None, quality=None)` |
| `tastes` | `context.persona_by_id[agent_id].tastes` | `self.context.persona_by_id[agent_id].tastes` |
| `now` | `order.received_at`（等于 `state.current_time`） | `state.current_time` |
| 分录次序 | 追加在这一份原有效果的分录之后 | 追加在完成效果三个成员的分录之后 |

### 放松需要那一笔

| 结论 | 方向 | 应得 `provided` | 实得 `applied` |
| --- | --- | --- | --- |
| `fatigued`、`store_fatigued` | `source` | `PALATE_FATIGUE_RELAXATION`（0.06） | `min(0.06, 1 − 放松需要)` |
| `familiar` | `drain` | `PALATE_FAMILIAR_RELAXATION`（0.05） | `min(0.05, 放松需要)` |
| 没有结论 | 无 | 无 | 无，证据为 `None` |

- 结算时的放松需要是这一份原有效果之后的值：腻着收一份饮料，放松需要是原值减 0.10 再加 0.06。
- 数额固定，与超出腻线多少无关：吃前厌倦存量 3.5859 的一份与 1.0 的一份都是 0.06。
- 上下界取 `RESOURCE_METAS["relaxation_need"]` 的 `bounds_max` 与 `bounds_min`，经 `ResourceLedger` 记账，越界在容差内钳到界上。
- 不新增唤醒原因、不改唤醒表：这一笔先落进世界，同一秒的 `felt_band_change` 判定读到的就是它之后的放松需要；睡着时照旧不叫醒。
- 量级：放松需要清醒时每小时涨 0.08，腻着吃一份相当于多攒 45 分钟，顺口一份相当于少攒 37.5 分钟。

#### 同一秒的不适脉冲

时钟一步里，活动效果与外卖送达先改世界，之后才结算不适脉冲。今天同一秒对放松需要的事件改动只有减（饮料、完成效果缓解），世界值 W 不大于身体结算记录的「结算后」S；吃腻那一笔是加，W 可以大于 S。现行脉冲按 S 求数额再加到 W 上，会使世界里的放松需要超过 1，提交时被 `validated_payload` 拒绝。所以 [`scheduling/clock/rhythm.py`](../../../src/worldmock/simulation_engine/scheduling/clock/rhythm.py) 的 `_apply_discomfort_pulse` 改为按两者中较大的那个求数额：

```python
def _apply_discomfort_pulse(agent, record: EventDraft, hours: float, target: int):
    """@brief 把不适脉冲施加到共同结算后的身体并写回这条身体结算记录。

    数额对着记录「结算后」的放松需要 S 与世界里此刻的放松需要 W（已含同一秒的收货、完成效果与胃口那一笔）中较大的
    那个算：min(1.0, max(S, W) + 0.10 × 小时数) − max(S, W)；为 0 时不记分录、身体不变。否则记录的「结算后」写 S 加这个
    数额、分录追加到记录上，世界里这位人物此刻的放松需要加分录登记的同一个数额；两边都不超过 1。
    """
    if not hours:
        return agent
    after = record.data["body_settlement"]["after"]
    base = max(after["relaxation_need"], agent.body.relaxation_need)
    apply_discomfort_pulse(agent.body.model_copy(update={"relaxation_need": base}), hours)
    flows = _resource_flows_data(agent.agent_id, target)
    if not flows:
        return agent
    added = sum(flow["amount"] for flow in flows)
    after["relaxation_need"] += added
    record.data["resource_flows"].extend(flows)
    relieved = agent.body.relaxation_need + added
    return agent.model_copy(update={"body": agent.body.model_copy(update={"relaxation_need": relieved})}, deep=True)
```

W 不大于 S 时 `base` 就是 S，结果与现行逐位相同；变异台账锚定的 `record.data["resource_flows"].extend(flows)` 一行原样保留。

### 只读、重放与恢复

- 读取不写状态：`stocks_at`、`decayed_stocks`、`taste_feeling`、`palate_lists`、`goods_palate` 都只返回新值；`TasteRow`、`TasteTable` 是冻结模型。环境层、搜索完结、个人助手卡片读口味表时只调用它们，读一百次与读一次，世界与结论都相同。观察在只读快照上并发构建，与这一点一致。
- 写只在两处：收货结算与做完供餐的事。收货对已送达的订单直接返回，不再调用 `settle_portion`；做完供餐的事只在做到末端的那一秒结算一次。屏障合并在最新已提交世界上重放受理的操作，沙盒世界整个丢弃，口味表不会双写。
- `settle_portion` 只依赖传入的人物、人设口味、这一份与此刻，不读模块状态、不抽随机数、不读墙钟；沙盒里的驿站取件与屏障重放里的同一次取件得到同一个结果。
- 口味表随世界写进每一个检查点；恢复、分支从同一张表继续，浮点存量经规范 JSON 往返逐位相同。代码身份变了的已有运行不能恢复或重放，不写迁移。

### 故障

本章不新增报错文字。

| 情形 | 结果 |
| --- | --- |
| 检查点里的口味表有负的或非有限的存量、负的时刻、未知字段 | `WorldState.model_validate` 抛 pydantic `ValidationError`，按现有的检查点加载失败处理 |
| 结算时放松需要越界（按上面的取法不会发生） | `ResourceLedger` 抛 `ResourceLedgerError("OUT_OF_BOUNDS")`，运行中止，不生成替代结果 |
| 档位不在四档里 | 人物声明加载时已按 `ReliefLevel` 拒绝（见「人物声明、版本、记录与导出」），结算时不会遇到 |

### 含义核对：精确场景

下面每个场景都按上面的公式、整秒时刻逐份算出，测试按同样的时刻断言。约定：

- `T0 = 1_767_225_600`（2026-01-01 00:00 UTC），第 d 天 hh:mm 是 `T0 + (d − 1) × 86400 + hh × 3600 + mm × 60`；只用到时刻之差，时区无关。
- 一顿饭是第 d 天 12:00 吃下的一份。场景经真实写路径 `settle_portion` 吃，经 `stocks_at` 加 `taste_feeling` 读，不在测试里重写换算。
- 「第 d 天中午腻（顺口）」指第 d 天 12:00、这一天的一份吃下去之前那一行的感觉；当天吃这一份时，它的胃口结论就是这个感觉（没有商铺、品质好时）。「吃上 N 回算常吃」指吃下第 N 份之后那一刻习惯存量达到 1、吃下第 N − 1 份之后还不到 1。「当晚」「当天晚上」指当天 18:00。「歇一天」指那一天不吃这一样，次日 12:00 检查。
- 存量写到小数点后四位，测试用 `pytest.approx(abs=1e-4)`；判定按原值。

#### 重样厌倦度

熟店依恋度取 `none`，每份品质好，商品行，没有商铺。

| 档位 | 提案里的说法 | 进食 | 检查时刻：厌倦存量 → 判定 |
| :---: | --- | --- | --- |
| `none` | 天天吃也不腻 | 第 1 至 30 天 | 每天 12:00 与 18:00：0.0 → 不腻 |
| `low` | 连吃两天，只在吃完当晚不想再吃同款 | 第 1 天 | 第 1 天 18:00：0.6682 → 不腻 |
| `low` | 同上 | 第 1、2 天 | 第 2 天 12:00 吃前：0.4725 → 不腻；第 2 天 18:00：1.0891 → 腻；第 2 天 22:00：1.0084 → 腻；第 2 天 23:00：0.9891 → 不腻；第 3 天 12:00：0.7701 → 不腻 |
| `low` | 连吃四天，第五天中午还腻，歇一天就好 | 第 1 至 4 天 | 第 2、3、4 天 12:00 吃前：0.4725、0.7701、0.9576 → 都不腻；第 5 天 12:00：1.0757 → 腻；第 5 天不吃，第 6 天 12:00：0.6777 → 不腻 |
| `medium` | 吃完当天晚上不想再吃同款 | 第 1 天 | 第 1 天 18:00：1.2473 → 腻；第 2 天 12:00：0.8819 → 不腻 |
| `medium` | 连吃两天，第三天还腻，歇一天就好 | 第 1、2 天 | 第 2 天 12:00 吃前：0.8819 → 不腻；第 3 天 12:00：1.4375 → 腻；第 3 天不吃，第 4 天 12:00：0.9056 → 不腻 |
| `high` | 吃一顿，第二天还腻 | 第 1 天 | 第 2 天 12:00：1.3859 → 腻；第 3 天 12:00：0.8731 → 不腻 |
| `high` | 连吃两天，后面两天都腻 | 第 1、2 天 | 第 3 天 12:00：2.2590 → 腻；第 4 天 12:00：1.4231 → 腻；第 5 天 12:00：0.8965 → 不腻 |

同一组数换成腻到几点：`low` 连吃两天腻到第 2 天 22:25:58，连吃四天腻到第 5 天 15:47:28；`medium` 吃一顿腻到第 2 天 05:28:31，连吃两天腻到第 4 天 06:50:58；`high` 吃一顿腻到第 3 天 04:57:00，连吃两天腻到第 5 天 06:19:27。

#### 熟店依恋度

重样厌倦度取 `none`，每份品质好，商品行，没有商铺。「之后」是吃下那一份之后那一刻的习惯存量。

| 档位 | 提案里的说法 | 进食 | 断言 |
| :---: | --- | --- | --- |
| `none` | 吃多少回都不算常吃的 | 每天一份，60 天 | 习惯存量始终是 0.0，从不顺口 |
| `low` | 一两天吃一回、每回品质都好，吃上八九回才算常吃 | 每天一份 | 第 7 份之后 0.9531 → 不顺口；第 8 份之后 1.0721 → 顺口 |
| `low` | 同上 | 每两天一份 | 第 8 份之后 0.9634 → 不顺口；第 9 份之后 1.0518 → 顺口 |
| `low` | 一周只吃一回养不成 | 每七天一份，60 份 | 每份之后都不到 1，最大 0.7271 |
| `medium` | 每回品质都好，吃上四回算常吃 | 每天一份 | 第 3 份之后 0.8711 → 不顺口；第 4 份之后 1.1428 → 顺口 |
| `medium` | 连吃十天后停下，大约还记一个月 | 第 1 至 10 天 | 第 10 天之后 2.5976；第 38 天 12:00（停下后第 28 天）1.0308 → 顺口；第 39 天 12:00 0.9974 → 不顺口 |
| `high` | 品质好的吃上两回就认准 | 每天一份 | 第 1 份之后 0.6 → 不顺口；第 2 份之后 1.1805 → 顺口 |
| `high` | 连吃十天后停下，大约还记五十天 | 第 1 至 10 天 | 第 10 天之后 5.1951；第 59 天 12:00（停下后第 49 天）1.0308 → 顺口；第 60 天 12:00 0.9974 → 不顺口 |

#### 三类人

每天 12:00 点同一份午饭，每份品质好，商品行，没有商铺；列的是每一份的胃口结论（第 1 天没有行，搜索行上是「尚未尝过」）。

| 类型 | 重样厌倦度 | 熟店依恋度 | 断言 |
| --- | :---: | :---: | --- |
| 死忠守旧客 | `none` | `high` | 第 1、2 天没有结论；第 3 至 30 天每天 `familiar`；30 天里任何时刻都不腻 |
| 日常轮换客 | `medium` | `medium` | 第 1、2 天没有结论；第 3 天 12:00 腻（厌倦 1.4375，习惯 0.5711）；第 3 天不吃，第 4 天 12:00 不腻也不顺口（厌倦 0.9056，习惯 0.5526），这一天吃的一份没有结论 |
| 喜新尝鲜客 | `high` | `none` | 第 1 天没有结论；第 2 至 30 天每天 `fatigued`；习惯存量始终是 0.0，从不顺口 |

日常轮换客改成每三天吃一回（第 1、4、7、……、58 天），第 1 至 60 天每天 12:00 检查（吃的那天在吃之前）：

- 腻的日子恰是吃过之后的第二天，从第 4 天那一份起：第 5、8、11、……、59 天。
- 顺口的日子恰是 {吃的那天 + 2：吃的那天不早于第 13 天} 与 {吃的那天：不早于第 16 天} 的并：第 15、16、18、19、21、22、……、57、58、60 天。
- 所以从第 16 天起，每个吃的那天中午顺口、次日中午腻、再次日中午又顺口；提案说的「吃上四五周之后」那一段（第 28 至 60 天）每一轮都是这样，测试对第 28 至 58 天的每个吃的那天断言这三天依次是 `familiar`、`fatigued`、`familiar`，并断言上面两个日子集合整体相等。

验收要求「同一串进食记录」下三类人方向相反，用上面这一串每三天一回、60 天的进食：

| 类型 | 腻的日子 | 顺口的日子 |
| --- | --- | --- |
| 死忠守旧客（`none`、`high`） | 没有 | 第 5 至 60 天每一天 |
| 日常轮换客（`medium`、`medium`） | 第 5、8、……、59 天 | 第 15、16、18、19、……、58、60 天：先腻（第 5 天）后回馋（第 15 天） |
| 喜新尝鲜客（`high`、`none`） | 第 2 天，以及每个吃的那天（不早于第 4 天）之后的两天：第 5、6、8、9、……、59、60 天 | 没有 |

#### 稳定下来的节奏

每天 12:00 检查这一样，腻就不吃、不腻就吃，第 1 至 30 天吃的日子恰为：

| 重样厌倦度 | 吃的日子 | 提案里的说法 |
| :---: | --- | --- |
| `low` | 1、2、3、4、6、7、9、10、12、13、15、16、18、19、21、22、24、25、27、28、30 | 三天里吃两天 |
| `medium` | 1、2、4、6、8、……、28、30 | 隔一天吃一回 |
| `high` | 1、3、6、9、……、27、30 | 三天吃一回 |

在家天天吃同一顿（供餐的事那一行，没有品质）的节奏与此相同，厌倦存量与品质无关。

#### 品质权重

- 期望权重用生产的 `goods_quality` 与 `TASTE_QUALITY_WEIGHTS` 算：对标准正态的 20000 个中点分位数 z_i = `NormalDist().inv_cdf((i + 0.5) / 20000)`，以一个 `gauss(mu, sigma)` 返回 `mu + sigma × z_i` 的替身作随机流，取 20000 个品质权重的平均。求积误差不超过 0.00015。
- 「评分约 3.1 以下的店，平均下来习惯存量涨不起来」：评分 3.1 时期望权重 −0.0133，3.11 时 −0.0032，3.12 时 +0.0069；零点在 3.11 与 3.12 之间。测试断言评分 3.1 与 3.11 为负、3.12 为正。
- 「四星店平均每份相当于 0.68 份品质好的」：评分 4.0 时期望权重 0.6787，测试断言 `round(值, 2) == 0.68`。
- 「依恋度高的人连吃两周后，要连着 5 份坏才不再顺口」：熟店依恋度 `high`、重样厌倦度 `none`，第 1 至 14 天每天一份好，第 14 份之后 6.8382；从第 15 天起每天一份坏：第 1 至 4 份坏之后依次 5.4162、4.0403、2.7091、1.4212，都顺口，第 5 份坏之前（第 19 天 12:00）1.3750 仍顺口；第 5 份坏之后 0.1750，不顺口。这些坏的一份都没有结论（顺口但品质是坏）。
- 「刚吃了三回、才认准的时候，一份坏就掉」：同样的人第 1 至 3 天每天一份好，第 3 份之后 1.7422；第 4 天 12:00 吃前 1.6856（顺口），吃下一份坏：这一份没有结论，之后 0.4856，不顺口。

#### 商铺行

同一家店，每天 12:00 换一样没吃过的商品（每天一个新的商品身份），每份品质好，到店，熟店依恋度取 `none`；断言的是商铺行与每一份的结论（商品行每天都是新的，不腻也不顺口）。

| 重样厌倦度 | 提案里的说法 | 断言 |
| :---: | --- | --- |
| `medium` | 在同一家店换着样连吃四天，第五天这家店也腻 | 商铺行 12:00 吃前：第 2 至 5 天依次 0.4410、0.7188、0.8938、1.0040；第 1 至 4 天的一份没有结论，第 5 天的一份是 `store_fatigued` |
| `high` | 连吃两天，第三天就腻 | 第 2 天 12:00 吃前 0.6930，这一份没有结论；第 3 天 12:00 吃前 1.1295，这一份是 `store_fatigued` |
| `low` | 基本不会对整家店腻 | 60 天里每天 12:00 吃前与 13:00 都不腻（13:00 最大 0.9941）；第 9 天那一份吃下之后不到 1，第 10 天那一份吃下之后 1.0034，过线最长 41.5 分钟 |

「基本不会」的确切读法就是最后一行：吃饭时与饭后一小时都不腻，只在连吃十天以后、刚吃下的那几十分钟里过线。

#### 在家天天吃同一顿

供餐的事那一行，没有品质（按中），没有商铺，每天 12:00 一份，30 天：

| 重样厌倦度 | 结论为 `fatigued` 的日子 | 提案里的说法 |
| :---: | --- | --- |
| `low` | 第 5 至 30 天每一天，共 26 份 | 第五天起几乎顿顿是腻着吃的 |
| `medium` | 第 3 至 30 天每一天，共 28 份 | 第三天起 |
| `high` | 第 2 至 30 天每一天，共 29 份 | 第二天起 |

没有品质按中计，养成常吃的次数是品质好的一倍：熟店依恋度 `high` 第 3 份之后 0.8711、第 4 份之后 1.1428；`medium` 第 7 份之后 0.9531、第 8 份之后 1.0721。

## 写入点：收货、供餐的事与存下来的食材包

[提案](PROPOSAL.md)「口味表怎么记、怎么算」规定口味表只在两种时刻写：真实收货结算的那一刻，和在地点做完一件供餐的事的那一秒。「吃腻、吃顺口对放松需要的影响」规定同一时刻结算放松需要的那一笔。「所用的食材包改为存下来」规定所用的食材包在收到时记下、开始做饭时存进活动。本章写这三件事在代码里落在哪里、按什么次序发生、写下什么证据，以及重放和恢复时的表现。两处写入点都只决定「这一份记在谁头上、有没有商铺、有没有品质」，吃下一份的编排只有「口味规则与口味表」里的 `settle_portion` 一处；两处写出的胃口结论只是代码，人物看到的半句由「人物看到什么」从事件读出。

```mermaid
sequenceDiagram
    participant W as 写入点（收货或做完供餐的事）
    participant P as settle_portion
    W->>W: 先结算这一份原有的效果（到店与外卖再抽品质）
    W->>P: 人物、人设口味、Portion、此刻
    P->>P: 按吃之前的存量定结论，结算放松需要那一笔，写这一行与商铺行
    P-->>W: 新人物、胃口结论证据、零或一条分录
    W->>W: 证据进事件，分录接在原有分录之后
```

### 收货结算

[`commerce/fulfillment/receipt.py::settle_receipt`](../../../src/worldmock/simulation_engine/commerce/fulfillment/receipt.py) 是到店拿到、外卖送到、驿站取件和即时到账共用的唯一收货入口。签名不变：`settle_receipt(state: WorldState, context, order_id: str) -> ReceiptOutcome`。

| 履约 | 谁调用 | 写的行 | 品质 |
| --- | --- | --- | --- |
| 到店拿到 `pickup` | `StorefrontRuntime._pay_order`（购买完成那一秒） | 商品一行，加实际卖出分店 `order.store_id` 一行（按一半记） | 这一份抽到的品质 |
| 外卖送到 `delivery` | `effects._deliver_orders` → `commerce.deliver_order` | 商品一行，加实际卖出分店一行（按一半记） | 这一份抽到的品质 |
| 驿站取件 `station_pickup` | `InteractivityRuntime._collect` → `StorefrontRuntime.collect_parcels` → `parcel.collect_parcels` | 只写商品一行 | 没有，按中计 |
| 即时到账 `instant` | `StorefrontRuntime._pay_order`（付款当秒） | 只写商品一行 | 没有，按中计 |

只有品类是食品、零食或饮料（`order.category in FOOD_GOODS_CATEGORIES`）的记录写口味表。品类是 `goods` 的记录（包括食材包）不写，也不带 `palate` 键。一条履约记录就是一份（`quantity` 恒为 1），所以一份写一次，同款两份写两次。商铺行只在有实际卖出分店时写。到店与外卖的记录上 `store_id` 是实际卖出分店；快递报价（`purchase_offers.courier_offer`）不带店，即时到账的 `store_id` 由 `DeliveryState.validate_instant_fulfillment` 保证为空，所以驿站取件与即时到账的 `store_id` 都是 None。因此直接传 `order.store_id`，不另加判断。

改后的次序（只列与现在不同或相关的步骤）：

1. 订单不存在报 `BusinessRuleError("ORDER_NOT_FOUND")`；已送达的订单直接返回 `ReceiptOutcome(state, order, ())`，不碰世界，所以不写口味表、不结算那一笔。这两步不变。
2. `_require_receipt` 核对付款、到期和驿站在站，然后订单改为 `delivered`，`received_at = state.current_time`。这两步不变。
3. `_receipt_effect` 结算这一份原有的效果：食品与零食的热量经 `body.food_intake`，饮料与商品减 0.10 放松需要。不变。
4. 到店与外卖抽品质。抽到的品质存进局部变量 `quality`，再 `evidence.update(store_id=order.store_id, quality=quality)`；其余履约 `quality` 为 None。
5. 人物换上原有效果结算之后的身体。
6. 品类属于 `FOOD_GOODS_CATEGORIES` 时调 `_eat_portion`：吃下这一份，把胃口结论写进 `evidence["palate"]`，把那一笔的分录追加到 `evidence["resource_flows"]` 末尾。
7. 世界换上新订单与新人物（身体与口味表一起换），组收货草稿，然后调 `reset_on_receipt`（其中记下食材包，见下文「收到食材包时记下」）。

```python
def _eat_portion(owner: AgentState, order: DeliveryState, quality: GoodsQuality | None, evidence: dict,
                 context) -> AgentState:
    """@brief 吃下收到的这一份：商品一行，有实际卖出分店时另写分店一行；胃口结论记进证据，那一笔接在原有分录之后。"""
    portion = Portion(kind="goods", key=order.goods_id, store_id=order.store_id, quality=quality)
    owner, palate, flows = settle_portion(owner, context.persona_by_id[owner.agent_id].tastes, portion,
                                          order.received_at)
    evidence["palate"] = palate
    evidence["resource_flows"].extend(flows)
    return owner
```

`settle_receipt` 的主体改为：

```python
    owner = state.agents[order.agent_id]
    body, evidence = _receipt_effect(owner.body, order, context)
    quality = None
    if order.fulfillment in {FulfillmentKind.PICKUP, FulfillmentKind.DELIVERY}:
        stream = random_stream(state.random_state, f"goods-quality:{order.order_id}")
        quality = goods_quality(context.catalog.locations[order.store_id].rating, stream)
        evidence.update(store_id=order.store_id, quality=quality)
    owner = owner.model_copy(update={"body": body}, deep=True)
    if order.category in FOOD_GOODS_CATEGORIES:
        owner = _eat_portion(owner, order, quality, evidence, context)
    changed = state.model_copy(update={"deliveries": {**state.deliveries, order_id: order},
        "agents": {**state.agents, owner.agent_id: owner}}, deep=True)
```

docstring 改为「已送达重放无效果，未付款永不收货，到站仅本人在站领取；食品、零食、饮料在这一份原有的效果与品质之后吃下这一份（docs/design/04-simulation-engine.md「购买、付款与收货」）」。`_food_effect` 里对 `body.food_intake` 的局部导入不动，导入图的登记照旧有效。

收货事件 `goods_received` 的 `data` 在原有键上多一个 `palate`，只在食品、零食、饮料上出现。顶层 `provided`、`applied`、`efficiency` 保持原义，只描述这一份原有的效果，不含那一笔。例：日常轮换客第二天中午收到同一份外卖套餐。

```json
{"kind": "goods_received", "order_id": "order-…", "payer_id": 1, "goods_id": "beef-noodles", "category": "meal",
 "quantity": 1, "destination_id": "home", "recipient_location_id": "home", "recipient_asleep": false,
 "provided": 600, "applied": 540.0, "efficiency": 0.9,
 "resource_flows": [
   {"resource": "energy_kcal", "owner": "agent:1", "direction": "source", "amount": 540.0,
    "cause": "settle:shared:energy_kcal"},
   {"resource": "relaxation_need", "owner": "agent:1", "direction": "source", "amount": 0.06,
    "cause": "palate:verdict"}],
 "store_id": "noodle-1", "quality": "好",
 "palate": {"verdict": "fatigued", "provided": 0.06, "applied": 0.06}}
```

饮料收货时原有分录是 `goods:receipt` 的 0.10 `drain`，那一笔接在它后面。所以一份腻着喝的饮料是先减 0.10、再加 0.06；放松需要先被缓解，再被那一笔推高，两步各自到界为止。

一次购买里的同款多份按订单逐条结算，同一秒先后进行。后一份的结论读的是前一份写进之后的口味表（同一秒的换算不衰减）。例如重样厌倦度中档的人一次买两份同款，第一份没有结论，第二份是「腻了」。同一家店一次买三样不同的东西，中档的人第三份是「这家店腻了」。

驿站取件发生在一次开始受理之内：先在沙盒世界里算一次；屏障合并时在已提交世界上重放受理，再算一次，提交的是重放的结果。那一笔写在独立的 `goods_received` 环境事件上，不写进 `action_result`，所以 `merger._apply_prelude_relaxation` 与 `sandbox._prior_pulse_applied` 不会把它当成拒绝脉冲。

### 做完供餐的事

供餐的事是绑定到地点类型、`completion_effects` 不为 null 且 `completion_effects.food` 为 `meal` 或 `snack` 的内容。工具层 note 的「供一餐」「供一份零食」（`location_activities._food_notes`）用的是同一个判定。app 内容不能写 `completion_effects`，所以永远不是。数据集仓库本机副本里的 `0001` 与 `0004` 中，这类内容是「吃饭」「吃晚饭」（系列中供一餐的那一集）、「做早餐」「一家人吃午饭」「和同事聚餐」。「做午饭」凭食材包状态，但不写 `food`，所以不是供餐的事：它存所用的食材包、写三种食材包句，但不写口味表。

写入点在 [`activities/content/interact.py::InteractivityRuntime.settle_completion`](../../../src/worldmock/simulation_engine/activities/content/interact.py)，与现有完成效果同一时刻、同一条件。它只由 `TimeAdvanceCoordinator._apply_activity_effect` 在 `runtime.advance` 之后调用。两个提前返回保持原文：`if evidence is None or not evidence["completed"]:` 与 `if effects is None:`，变异台账锚着这两行。所以下面这些情形与完成效果完全一样：

| 情形 | 写不写 |
| --- | --- |
| 这条内容做到末端的那一秒（系列是刚做完的那一集） | 写一份 |
| 暂停后恢复、做完 | 写一份 |
| 恰在运行截止那一秒做完 | 写一份（推进先于截断） |
| 提前结束（含被结束而记为做完一轮） | 不写 |
| 运行截止时没做完（截断） | 不写 |
| 同一件事再做一遍 | 再写一份，没有次数限制 |
| 系列里没写 `food` 的那几集 | 不写 |
| 一项活动里两集都写了 `food` | 各写一份，各自的结论记在各自那条 `activity_progress` 上 |
| 从检查点恢复 | 不重复写：做完那一秒的结算已在世界里 |

`settle_completion` 改为：

```python
        agent = state.agents[activity.agent_id]
        body, settled, entries = settle_completion_effects(
            agent.body, effects, self.context.bodies[agent.agent_id], RELIEF_PER_HOUR)
        agent = agent.model_copy(update={"body": body}, deep=True)
        flows = [{"resource": entry.resource, "owner": f"agent:{agent.agent_id}", "direction": entry.direction,
                  "amount": entry.amount, "cause": entry.cause} for entry in entries]
        palate = None
        if effects.food is not None:
            agent, palate, eaten = settle_portion(agent, self.context.persona_by_id[agent.agent_id].tastes,
                                                  _meal_portion(activity, evidence["content_id"]),
                                                  state.current_time)
            flows.extend(eaten)
        content = {**evidence, "completion_effects": {**settled, "palate": palate}}
        return _put_agent(state, agent), content, validate_resource_flows(flows)
```

docstring 补「写了 food 的内容另吃下一份（_meal_portion 决定记在谁头上），胃口结论作为第四个成员 palate 写进 completion_effects，那一笔的分录接在完成效果分录之后」。

这一份记在谁头上，由模块私有函数决定：

```python
def _meal_portion(activity: ActivityState, content_id: str) -> Portion:
    """@brief 做完供餐的事吃下的一份：活动存着收到的食材包时记在那件食材包商品头上，否则记在刚做完的这条内容头上；
    没有卖出商铺，没有品质（按中计）。"""
    kit = activity.kit
    if kit is not None and kit.goods_id is not None:
        return Portion(kind="goods", key=kit.goods_id, store_id=None, quality=None)
    return Portion(kind="contents", key=content_id, store_id=None, quality=None)
```

| 这一顿 | 写的行 | 名称（显示时从冻结目录取） |
| --- | --- | --- |
| 用了收到的食材包（活动的 `kit.goods_id` 不为空） | `taste_table.goods[kit.goods_id]` | 食材包商品的 `name`，例如「红烧肉配清炒豌豆尖一人份食材包」 |
| 用了家里原有的食材（`kit` 的两项都为空） | `taste_table.contents[content_id]` | 这条内容的 `title`，例如「吃饭」 |
| 这件事不凭食材包状态（`kit` 为 null） | `taste_table.contents[content_id]` | 这条内容的 `title`，例如「做早餐」「和同事聚餐」 |

`content_id` 是 `advance` 证据里刚做完的那一条（系列是那一集，不是接下来那一集）。这条路上没有卖出商铺，不写商铺行，结论不会是 `store_fatigued`；没有品质，按中计。收到的食材包作为食品吃下时（某件 `meal` 商品同时是重置商品），和做饭用它共用同一个商品行。

完成效果证据的 `completion_effects` 由三个成员变为四个：`food`、`relaxation_relief`、`social_relief`、`palate`。`palate` 在 `food` 为 null 时恒为 null；`food` 不为 null 时为 null（没有半句、没有那一笔）或 `{verdict, provided, applied}`。第四个成员由 `settle_completion` 加上；`completion_effects.settle_completion_effects` 仍是只结算三个成员、返回三个成员证据的纯身体函数，它的签名、证据与测试都不变。那一笔的分录接在完成效果成员的分录之后。时间推进把这些分录整体排在这条 `activity_progress` 的 `resource_flows` 最前（`time_advance.py` 不改），所以次序是：`food` 补能，两项缓解，胃口那一笔，最后是缓冲里剩下的分录。

```json
"content": {"content_id": "home-dinner-2-eat", "app_id": null, "completed": true, "…": "…",
  "completion_effects": {"food": {"tier": "meal", "provided": 600, "applied": 540.0, "efficiency": 0.9},
    "relaxation_relief": null, "social_relief": null,
    "palate": {"verdict": "familiar", "provided": 0.05, "applied": 0.05}}},
"resource_flows": [
  {"resource": "energy_kcal", "owner": "agent:1", "direction": "source", "amount": 540.0,
   "cause": "settle:shared:energy_kcal"},
  {"resource": "relaxation_need", "owner": "agent:1", "direction": "drain", "amount": 0.05,
   "cause": "palate:verdict"}]
```

`completion_effects.py` 的模块说明补一句：「做完供餐的事时，调用方在这三个成员之后另吃下一份（simulation_engine/body/palate.py），并在证据里加第四个成员 palate；本模块不读口味表。」

### 存下来的食材包

#### 状态模型

[`state/world/activity.py`](../../../src/worldmock/state/world/activity.py) 新增值模型，定义在 `ActivityState` 之前；`settled_text.py` 里的同名 dataclass 删除：

```python
class KitUse(FrozenModel):
    """@brief 所用的食材包：重置食材包状态的那件商品与收到时刻；两项同为空表示家里原有的食材。"""

    #: 重置这个状态的商品身份；家里原有的食材为空。
    goods_id: str | None = Field(min_length=1)
    #: 收到这件商品的时刻（UTC 纪元秒）；家里原有的食材为空。
    received_at: int | None = Field(ge=0)

    @model_validator(mode="after")
    def validate_pairing(self) -> "KitUse":
        """@brief 商品与收到时刻同为空或同不为空。"""
        if (self.goods_id is None) != (self.received_at is None):
            _LOGGER.error("Grocery kit goods and receipt time disagree")
            raise ValueError("kit goods_id and received_at must both be set or both be null")
        return self
```

两个字段都必填，没有缺省值。记录里不写状态名：人物一侧状态名是字典的键，活动一侧状态名就是当前内容的 `consumes_state`。

`ActivityState` 在 `travel_method_id` 之后加一个顶层字段，不放进 `data`。`_continue` 在系列接下一集时会重建 `data`，而 `activity_validation._CONTENT_FIELDS` 是 `data` 的闭集：

```python
    # 开始时用掉食材包状态的地点 interact 活动所用的食材包（开始那一刻写下，之后不变）；其他活动为空。
    kit: KitUse | None = None
```

模型上不加按活动种类的检查，与 `travel_method_id` 相同：`kit` 只由开始一件凭食材包状态的事时写入，其他活动由构造得到 `None`。

[`state/world/agent.py`](../../../src/worldmock/state/world/agent.py) 的 `AgentState` 在 `lodging_stays` 之后、`taste_table` 之前加一个字段与一个模型校验器（`agent.py` 从 `worldmock.state.world.activity` 导入 `KitUse`，同属基础模块）：

```python
    #: 各食材包状态最近一次被商品重置：食材包状态名 -> 那件商品与收到时刻；从没被商品重置过的状态没有条目。
    kit_resets: dict[str, KitUse] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_kit_resets(self) -> "AgentState":
        """@brief 食材包重置记录只记被商品重置的状态：每一条都写着那件商品与收到时刻。"""
        if any(kit.goods_id is None for kit in self.kit_resets.values()):
            _LOGGER.error("Agent %d kit_resets entry has no resetting goods", self.agent_id)
            raise ValueError("kit_resets entries must name the resetting goods")
        return self
```

`world_setup._initial_agent` 不用改，初值是空字典。

#### 收到食材包时记下

[`scheduling/callbacks/callbacks.py::reset_on_receipt`](../../../src/worldmock/simulation_engine/scheduling/callbacks/callbacks.py) 是收货时求值回调的唯一位置，四种履约都经 `settle_receipt` 走到它。函数开头取一次 `kits = catalog.kit_states()`。在 `goods_id in declaration.reset_on_goods` 分支里，`payload = StateResetResult(...)` 之后加一行（随后写回 `callback_states` 的那一句照旧作用在这个 `agent` 上）：

```python
            agent = _record_kit(agent, kits, name, KitUse(goods_id=goods_id, received_at=receipt.occurred_at))
```

```python
def _record_kit(agent: AgentState, kits: frozenset[str], name: str, kit: KitUse) -> AgentState:
    """@brief 食材包状态被商品重置时记下这件商品与收到时刻，后收到的顶掉先收到的；别的状态原样返回。"""
    if name not in kits:
        return agent
    return agent.model_copy(update={"kit_resets": {**agent.kit_resets, name: kit}})
```

只在 `reset_to_cap` 时记，状态此前已在上限也记，这与被删除的推导「后收到的顶掉先收到的」相同。`gain_on_goods` 累加不记；重置不是食材包状态的状态（没有供餐内容凭它，或者它是 `reset_on_goods` 为空的食品状态）也不记。`receipt.occurred_at` 就是收货那一秒。`after = min(declaration.cap, before + 1)` 一行原文不动（变异台账锚着它）。函数没有匹配任何状态时仍原样返回同一个 `state` 对象。docstring 补「重置的是食材包状态时，在人物状态里记下这件商品与收到时刻」。

#### 开始做饭时存进活动

[`InteractivityRuntime._consume`](../../../src/worldmock/simulation_engine/activities/content/interact.py) 签名与 `start` 里的调用行 `changed, consumed = self._consume(changed, activity)` 保持原文（变异台账锚着它）。在 `consume_callback_state` 之后加：

```python
        if content.consumes_state in self.context.catalog.kit_states():
            changed = _use_kit(changed, activity.activity_id, content.consumes_state)
        return changed, [draft]
```

```python
def _use_kit(state: WorldState, activity_id: str, kit_state: str) -> WorldState:
    """@brief 开始凭食材包状态的事：把本人这个状态最近一次被商品重置的记录抄一份存进活动；从没被重置过时存家里原有的食材。"""
    activity = state.activities[activity_id]
    record = state.agents[activity.agent_id].kit_resets.get(kit_state)
    kit = KitUse(goods_id=None, received_at=None) if record is None else record.model_copy()
    used = activity.model_copy(update={"kit": kit})
    return state.model_copy(update={"activities": {**state.activities, activity_id: used}}, deep=True)
```

`record.model_copy()` 造新对象，同一个对象不会同时挂在人物与活动下（[状态与序列化](../../design/09-io-formats.md)「世界、人物与活动」）。`_consume` 排在 `_collect` 之后，所以在驿站同一次受理里领到的食材包，正是这次用的那一份。`start` 的返回改为 `return changed, changed.activities[activity.activity_id], [*receipts, *consumed]`，交回的是存了 `kit` 的那一份活动；`StartGroups._result` 本来就从 `changed.activities` 取快照，开始结果的快照因此带 `kit`。`_consume` 与 `start` 的 docstring 补「凭的是食材包状态时，同时把所用的食材包存进活动」。

只有开始会存。恢复暂停的活动（`resume`）、系列自动接下一集（`_continue` 用 `model_copy` 只改 `data` 等字段，顶层的 `kit` 原样带过去）、提前结束、运行截止都不改 `kit`。开始之后又收到食材包，只改 `kit_resets`，正在做和暂停着的活动的 `kit` 不变。

#### 六处读者改读活动里的记录

| 读者 | 改动 | 写出的句子（逐字不变） |
| --- | --- | --- |
| 进度层带入记录 | [`progress_layer.py`](../../../src/worldmock/simulation_engine/observation/layers/progress_layer.py)：`progress_view(context, store, published)`、`tool_call_record(context, request, result)`、`_carried_records(context, store, stay)`、`_carried_record(context, store, activity)` 去掉 `kits` 参数；`agent_events(store, context.agent_id)`；删去对 `KitUse` 的导入。[`observe.py`](../../../src/worldmock/simulation_engine/observation/layers/observe.py) `_observation_bundle` 调用改为 `progress_layer.progress_view(layer, self.context.store, memory.published)` | 结果式 |
| 开始与终结结果 | [`result_projection.py`](../../../src/worldmock/simulation_engine/observation/layers/result_projection.py)：`public_result(result, inputs)`、`_details(result, inputs)`、`_interact_details(activities, inputs)`、`_done_contents(activities, inputs)` 去掉 `kits`。两处都用新私有函数 `_snapshot_kit(activity: dict) -> KitUse \| None`（`None if activity["kit"] is None else KitUse.model_validate(activity["kit"])`）从快照取；`_summary(content, kit, inputs)` 的条件改为 `if kit is None: return content.summary`。导入 `from worldmock.simulation_engine.observation.wording.settled_text import KitUse, kit_phrase` 改为 `from worldmock.state.world.activity import KitUse` 加 `from worldmock.simulation_engine.observation.wording.settled_text import kit_phrase`。[`sandbox.py`](../../../src/worldmock/simulation_engine/decisions/sandbox.py) 两处、[`merger.py`](../../../src/worldmock/simulation_engine/decisions/merger.py) 一处改为两个参数 | 结果式：`〈摘要〉用的是M月D日收到的〈商品名〉。`／`〈摘要〉用的是家里原有的食材。` |
| 今天条目 | [`entries.py::_ending_line`](../../../src/worldmock/simulation_engine/observation/memory/entries.py)：`tail = "" if activity.kit is None else "，" + kit_phrase(activity.kit, scope.book.catalog, zone, True)`，`activity` 是 `facts.snapshots[...]` 里由结果快照校验出的 `ActivityState` | 短式：`，用M月D日收到的〈商品名〉`／`，用家里原有的食材` |
| 月、年次数统计 | [`days.py::count_lines`](../../../src/worldmock/simulation_engine/observation/memory/days.py)：先取 `activity = cached.snapshots[activity_id][-1][1]`，`activity.kit is not None and activity.kit.goods_id is not None` 时按 `catalog.goods[activity.kit.goods_id].name` 计一次，仍在 `_COUNTED_STATUSES` 过滤之前；`published_today`、`past_day_entries`、`count_lines` 的 `agent_events` 改为两个参数 | `〈食材包商品名〉 N 次` |
| 零点计划输入 | [`day_plan_inputs.py::_result_sentences`](../../../src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py)：`ActivityFacts(pause_intervals(environment), endings, app_progress(progress, {}))`；`ending_lines` 经 `activity_sentence` 读世界里那项活动的 `kit`；docstring「开始时用掉食材包状态的带完整式食材包句」改为「存着所用的食材包的带完整式食材包句」 | 完整式：`，用的是M月D日收到的〈商品名〉`／`，用的是家里原有的食材` |
| 个人助手的上下文 | [`assistant_context.py::_public_views_before_cutoff`](../../../src/worldmock/simulation_engine/activities/assistant/assistant_context.py)：`agent_events(context.store, agent_id)`。`query_memories` 经 `memory_search` 读到的今天条目与往日条目由上面的今天条目写法给出 | 短式（条目原文） |

[`settled_text.py`](../../../src/worldmock/simulation_engine/observation/wording/settled_text.py) 同步改：

- `activity_sentence(context: LayerContext, activity: ActivityState, pauses: Sequence[tuple[int, int]] = (), app_progress: Mapping[str, str] | None = None) -> str`：interact 活动仍要求 `app_progress`；`activity.kit is not None` 时末尾接 `"，" + kit_phrase(activity.kit, context.catalog, zone, False)`。
- `ActivityFacts` 只剩 `pauses`、`endings`、`app_progress` 三个字段；`ending_lines` 不再传 `facts.kits`。
- `kit_phrase(kit: KitUse, catalog: Any, timezone: str, short: bool) -> str` 的函数体与输出不变，`KitUse` 改为从 `worldmock.state.world.activity` 导入。
- 模块与 `ActivityFacts` 的 docstring 去掉「各活动所用的食材包」。

其余跟着改的：[`memory_layer.py`](../../../src/worldmock/simulation_engine/observation/layers/memory_layer.py) 删去 `MemoryView.facts` 字段、`facts = activity_facts(...)` 一行和对 `activity_facts`、`ActivityFacts` 的导入，`persona_views` 改为 `agent_events(store, context.agent_id)`；[`entries.py`](../../../src/worldmock/simulation_engine/observation/memory/entries.py) 的 `agent_events(store: FootprintStore, agent_id: int) -> AgentEvents` 去掉 `states` 参数及其 docstring 一行。

#### 删除的推导与它的运行故障

| 删除 | 位置 |
| --- | --- |
| `KitUse` dataclass（换成状态模型）、`KitTrack`、`EMPTY_KIT_TRACK`、`track_kits` | `settled_text.py` |
| `ActivityFacts.kits` | `settled_text.py` |
| `AgentEvents.kits`、`agent_events` 的 `states` 参数与 `track_kits` 调用、`activity_facts` | `entries.py` |
| `MemoryView.facts` | `memory_layer.py` |
| 读者函数的全部 `kits` 参数 | `progress_layer.py`、`result_projection.py`、`settled_text.py` |
| 运行故障 `IntegrityError("Grocery kit use has no start result")`（日志 `Grocery kit use has no start result: <event_id>`） | `track_kits` |
| 运行故障 `IntegrityError("Action activity sentence has no grocery kit evidence")` | `activity_sentence` |

所用的食材包只剩活动上的 `kit` 一个出处。评估工具 `tools/analysis/memory_pilot.py` 按[评估](../../design/07-evaluation.md)的独立性要求，从导出事件里自行推导「做饭活动」；`reset_to_cap` 与 `consume_on_start` 事件都没有变，所以它不改。

#### 当场回传的结果

沙盒当场回传的工具结果与进度层用的是同一个 `public_result`。现在它读快照里的 `kit`，所以开始做饭的受理结果、结束做饭的终结结果当场就带结果式食材包句。[人物](../../design/06-agent.md)「进度层的下界与带入的记录」原本就写着「`result` 与 `AgentSandbox` 回传动作结果使用的是同一个公开投影（凭食材包状态的开始结果与完成结果带食材包句）」，那句话不改。句子文字与进度层里的逐字相同。

#### 检查点、恢复与分支

`kit_resets` 与活动的 `kit` 都是世界状态的一部分，随每个共同检查点保存，恢复、重新打开存储和分支后逐值相同。三种食材包句、次数统计都只读它们，不再从事件重算，也不再依赖「分批读与一次读完结果相同」。屏障合并在已提交世界上重放开始组，`_use_kit` 在那里再算一次，结果确定。反事实干预只改余额，不碰这两项。

恢复与写入只做模型上的结构检查：`KitUse` 两项一空一不空以 `kit goods_id and received_at must both be set or both be null` 拒绝，`kit_resets` 的值没有商品以 `kit_resets entries must name the resetting goods` 拒绝，经 pydantic 成为 `ValidationError`，写入与加载检查点都拒绝。不按冻结目录核对 `kit_resets` 的键、活动 `kit` 的商品，也不核对活动有没有 `kit` 与它的内容是否相符：引擎是唯一写入方，恢复先要求环境身份逐字节相同，键不会悬空；口味表与人物的 `content_progress` 同样不做这种核对。`callbacks.validate_callback_states` 与 `activities/lifecycle/activity_validation.py` 都不改。

## 人物看到什么

本章把口味表的状态和每一份的胃口结论变成人物看得到的字：环境层的 `palate`、搜索结果行与个人助手商品卡片上的短语、
收货句与做完供餐的事那一行末尾的半句、人设层口味的两句话、系统层的一段说明、日回顾模板的一句，以及这些字怎样进今天条目、
零点日记和「近三天」。口味表怎样写、怎样换算、一份的结论怎样定、放松需要那一笔怎样结算归「口味规则与口味表」与「写入点」两章；本章只读它们，
不写口味表，不改结论。

本章读取的、在别处定义的名字：

| 名字 | 所在 | 本章怎样用 |
| --- | --- | --- |
| `AgentState.taste_table: TasteTable`，`goods`、`contents`、`stores` 三个 `dict[str, TasteRow]`，键依次是商品身份、内容身份、商铺地点身份 | `state/world/agent.py`（「口味规则与口味表」） | 环境层清单与结果行结论只读 |
| `palate_lists(agent, catalog, now)`、`goods_palate(agent, catalog, row, now)`、`stocks_at(row, now)` | `simulation_engine/body/palate.py`（「口味规则与口味表」） | 环境层清单、结果行的结论代码；换算只有 `stocks_at` 一处 |
| `PalateVerdict`、`FOOD_GOODS_CATEGORIES` | [`exchange_engine/definitions/types.py`](../../../src/worldmock/exchange_engine/definitions/types.py) | 结论闭集（`get_args(PalateVerdict)`）；饮食三类 |
| `Catalog.kit_goods()` | [`resource_engine/catalog/models.py`](../../../src/worldmock/resource_engine/catalog/models.py) | 一件商品是不是食材包 |
| `goods_received.data["palate"]`：食品、零食、饮料的收货恒带，值为 `None` 或 `{"verdict", "provided", "applied"}` | 收货事件（「写入点」） | 收货句半句的唯一来源 |
| `activity_progress.data["content"]["completion_effects"]["palate"]`：同形，`food` 为空时为 `None`，结论不会是 `store_fatigued` | 活动进度事件（「写入点」） | 做完那一行半句的唯一来源 |
| `ActivityState.kit` 与〈食材段〉 | 「写入点」「存下来的食材包」 | 〈胃口段〉紧接在〈食材段〉之后 |

```mermaid
flowchart TD
    Table["口味表（人物状态）"] -->|"观察时刻只读换算"| Env["环境层 palate：fatigued / familiar 名称清单"]
    Table -->|"搜索或咨询完结那一秒只读换算"| Rows["answer_goods_rows：机器行写结论代码 palate"]
    Rows --> Public["public_goods_row：公开行写短语 palate"]
    Receipt["收货事件上的胃口结论"] --> Record["进度层 receipt 记录的 palate"]
    Receipt --> ReceiptLine["今天条目收货品质行 + 胃口段"]
    Meal["完成效果证据上的胃口结论"] --> Ending["今天条目结束行 + 胃口段"]
    ReceiptLine --> Full["条目全文 entry_full"]
    Ending --> Full
    Full --> Digest["零点日回顾输入；模板要求照实写进日记"]
    Digest --> Recent["记忆层「近三天」与 search_memory 查到的回顾"]
    Env --> Diff["跨唤醒差量：palate 变了整份写出"]
```

### 文字的唯一出处

人物看得到的胃口说法只在 [`state/observation/labels.py`](../../../src/worldmock/state/observation/labels.py) 定义一次，
搜索投影、收货句、今天条目与提示 Schema 都从这里取。选在 `state` 是因为 `agents` 的提示 Schema 不能导入 `simulation_engine`，
而 `state` 两边都能导入。新增内容：

```python
from collections.abc import Mapping
from types import MappingProxyType

#: 胃口结论 → 搜索结果行与个人助手商品卡片上的短语（docs/design/06-agent.md「进度、待办与记忆」goods_rows 的 palate）。
PALATE_ROW_PHRASES = MappingProxyType({"fatigued": "刚吃过有点腻", "store_fatigued": "这家店最近吃得多",
                                       "familiar": "常吃顺口", "untried": "尚未尝过"})
#: 胃口结论 → 收货句与做完供餐的事那一行末尾的半句，不含前导「，」（docs/design/06-agent.md「今天条目」〈胃口段〉）。
PALATE_TAILS = MappingProxyType({"fatigued": "连着吃有些腻了", "store_fatigued": "这家店连着吃有些腻了",
                                 "familiar": "还是吃惯的老味道"})
#: 环境层胃口两张名称清单各自的上限。
PALATE_LIST_LIMIT = 3

def palate_words(text: str, category: str) -> str:
    """@brief 胃口说法按商品品类定稿：饮料把「吃」换成「喝」，其余品类原样。"""
    return text.replace("吃", "喝") if category == "drink" else text

def palate_variants(table: Mapping[str, str]) -> tuple[str, ...]:
    """@brief 一张胃口说法表的全部写法（原样与饮料写法，去重，按表序），作提示 Schema 的取值闭集。"""
    return tuple(dict.fromkeys(text for phrase in table.values() for text in (phrase, palate_words(phrase, "drink"))))
```

`PALATE_TAILS` 的键恰是 `PalateVerdict` 的三个值，`PALATE_ROW_PHRASES` 的键恰是这三个值加上 `untried`（只有结果行有
「尚未尝过」）。`untried` 只在结果行的机器形式里出现，不写进任何事件的结论。

人物看到的全部说法逐字如下。饮料是品类 `drink` 的商品；食品、零食与食材包（品类 `goods`）都写「吃」；在地点做完供餐的事
记在食材包或那件事头上，从来不是饮料，也从来没有商铺，所以那一行只会出现「，连着吃有些腻了」与「，还是吃惯的老味道」两种半句。

| 结论 | 结果行短语 | 饮料的结果行短语 | 半句（接在「，」之后） | 饮料的半句 |
| --- | --- | --- | --- | --- |
| `fatigued` | 刚吃过有点腻 | 刚喝过有点腻 | 连着吃有些腻了 | 连着喝有些腻了 |
| `store_fatigued` | 这家店最近吃得多 | 这家店最近喝得多 | 这家店连着吃有些腻了 | 这家店连着喝有些腻了 |
| `familiar` | 常吃顺口 | 常喝顺口 | 还是吃惯的老味道 | 还是喝惯的老味道 |
| `untried` | 尚未尝过 | 尚未尝过 | — | — |

由此派生的两个闭集：结果行七个写法 `palate_variants(PALATE_ROW_PHRASES)` =（刚吃过有点腻、刚喝过有点腻、这家店最近吃得多、
这家店最近喝得多、常吃顺口、常喝顺口、尚未尝过），半句六个写法 `palate_variants(PALATE_TAILS)` =（连着吃有些腻了、
连着喝有些腻了、这家店连着吃有些腻了、这家店连着喝有些腻了、还是吃惯的老味道、还是喝惯的老味道）。

### 环境层的胃口

#### 形状与渲染

环境层多一个顶层键 `palate`，排在 `body` 之后，键序成为 `layer`、`observed_at`、`body`、`palate`、`location`、`weather`、
`duty`、`tomorrow`（`tomorrow` 仍是最后一个键）。`palate` 总是出现，不看饥饿档位，是闭合对象：

| 键 | 取值 |
| --- | --- |
| `fatigued` | 最近吃腻的：至多三个名称的数组，可以为空 |
| `familiar` | 常吃顺口的：至多三个名称的数组，可以为空 |

两张清单的规则：

| 规则 | 内容 |
| --- | --- |
| 换算 | 口味表每一行按观察时刻 `state.current_time` 只读换算：`stocks_at(row, now)` 给出厌倦存量与习惯存量；不写回状态 |
| `fatigued` 的成员 | 换算后 `taste_feeling(存量) == "fatigued"` 的行 |
| `familiar` 的成员 | 换算后 `taste_feeling(存量) == "familiar"` 的行，即不腻而习惯存量达到顺口线；所以同一行不会同时在两张清单里 |
| 次序 | `fatigued` 按厌倦存量从大到小，`familiar` 按习惯存量从大到小；存量相同时按名称的码点序，再按行类（商品、供餐的事、商铺）与行键升序 |
| 上限 | 各取前 `PALATE_LIST_LIMIT`（3）个 |
| 名称 | 商品行（含食材包）写 `catalog.goods[key].name`；供餐的事那一行写 `catalog.contents[key].title`；商铺行写 `catalog.locations[key].display_name`（分店带全角括号）；不去重，不同行同名时照列 |
| 三类行 | 商品、供餐的事和商铺都可以上榜；商铺行的存量按其自身数值与商品行一起排 |

渲染是环境层原有的紧凑 JSON。以提案的日常轮换客为例，周一、周二中午各吃一份程家小吃城的牛肉汤套餐，周三 11:40 的环境层：

```json
{"layer":"环境层","observed_at":"2026-01-07T11:40:00+08:00","body":{"appetite":"饿","sleepiness":"清醒","relaxation":"不闷","social":"不想找人"},"palate":{"fatigued":["牛肉汤（中）微辣+烧饼2个套餐"],"familiar":[]},"location":{"session_kind":"stay","name":"住处"},"weather":"晴","duty":null,"tomorrow":{"date":"2026-01-08","weekday":"星期四","day":null}}
```

商铺行此刻是两份各按一半记后换算的值，没到腻线，所以不在清单里。人物从没吃过任何东西时是
`"palate":{"fatigued":[],"familiar":[]}`。

#### 代码

清单由 `simulation_engine/body/palate.py` 的 `palate_lists` 算出（代码见「口味规则与口味表」「读写口味表」）：`_standing_rows` 依次取商品行、供餐的事那一行、商铺行三类，每类按行键升序（`sorted(rows.items())`），逐行用 `stocks_at` 换算并取名称；`taste_feeling` 给出每行此刻的感觉；`_ranked` 用稳定排序 `sorted(rows, key=lambda row: (-stock(row), row.name))`，存量与名称都相同的行保持行类、行键的先后，再取前 `PALATE_LIST_LIMIT` 个名称。

[`environment_layer.py`](../../../src/worldmock/simulation_engine/observation/layers/environment_layer.py) 的
`environment_layer(context, levels)` 在 `body` 之后插入一行
`"palate": palate_lists(context.agent, context.catalog, context.state.current_time),`；模块与函数文档串补「胃口只给名称」。
`_BODY_KEYS` 不变：`palate` 是顶层键，不放进 `body`，个人助手即时环境照旧只取 `_BODY_KEYS`。完整观察
（`ObservationBuilder._observation_bundle`）和沙盒重算（`ObservationBuilder.sandbox_layers`）调用同一个函数，所以两处结果相同。

[`prompt_schemas.py`](../../../src/worldmock/agents/prompt/prompt_schemas.py) 的 `ENVIRONMENT_LAYER_SCHEMA` 在 `body` 之后加必填键：

```python
#: 胃口：最近吃腻的与常吃顺口的名称清单，各至多 PALATE_LIST_LIMIT 个，可以为空。
_PALATE_NAMES = {"type": "array", "maxItems": PALATE_LIST_LIMIT, "items": _TEXT}
...
        "palate": _object({"fatigued": _PALATE_NAMES, "familiar": _PALATE_NAMES}),
```

不加 `uniqueItems`（不同行同名时照列）。上限从 `labels.py` 导入，Schema 里不写字面 3。

#### 差量与日会话

[`observe.py`](../../../src/worldmock/simulation_engine/observation/layers/observe.py) 的 `_environment_changes` 把比对元组改成
`("observed_at", "body", "palate", "location", "weather", "duty", "tomorrow")`。`palate` 走现有的整值分支：前后不同就把整个
`palate` 对象深拷贝写进差量，两张清单不拆开；相同就不写。文档串补「palate 变了整份输出」。

于是胃口的变化和其余环境键一样走日会话：

| 场合 | 人物收到什么 |
| --- | --- |
| 当日首次唤醒或日内 Compaction 重建 `messages[1]` | 完整环境层，含 `palate`（`prompt_capacity._rebuild_user_layers` 整层复制环境层，不浓缩） |
| 跨唤醒边界、搜索或个人助手恢复 | `BarrierMerger` 以 `DaySessionState.last_observed_layers` 为基准算出的差量里，清单变了时有 `{"环境层": {"palate": {...}}}`，例如套餐跌出腻线后是 `{"环境层": {"palate": {"fatigued": [], "familiar": []}}}` |
| 同一次唤醒内的零耗时回合 | 时钟不动，沙盒重算用同一函数；没有新的进食就没有 `palate` 差量 |

清单可以只因时间流逝而变（一行跌出腻线），这时下一次观察照样整份写出新的 `palate`。

#### 不是第五项体感，不叫醒人物

`palate` 不进 `projection.body_projection` 与 `felt.summarize_felt_levels`，`ObservationBuilder.snapshot_decision_references`
写进 `AgentState.felt_bands_at_last_decision` 的仍恰是四项体感，`rhythm._felt_levels` 与 `schedule.py` 的 `felt_band_change`
判定不读它，唤醒表 `WAKE_TRIGGERS` 不加行。清单变了不触发任何决策，只随下一次观察或差量带给人物；人物睡着时照现有规则不叫醒。
放松需要那一笔造成的跨档仍按现有 `felt_band_change` 处理，那是放松需要的变化，不是胃口清单的变化。

个人助手的即时环境 `assistant_activity._environment_snapshot` 不带 `palate`，代码不改。

### 搜索结果行与个人助手商品卡片的短语

#### 哪一行、写哪个

只对品类是食品、零食、饮料（`FOOD_GOODS_CATEGORIES`）或属于 `catalog.kit_goods()` 的商品行判断，其余商品行没有短语。
判断依次取第一个成立的：

| 次序 | 条件（换算到完结那一秒） | 结论代码 | 短语 |
| :---: | --- | --- | --- |
| 1 | 这件商品的商品行腻 | `fatigued` | 刚吃过有点腻 |
| 2 | 这一行的 `store_id` 不为空，且这家店的商铺行腻 | `store_fatigued` | 这家店最近吃得多 |
| 3 | 这件商品的商品行顺口（不腻且习惯存量达到顺口线） | `familiar` | 常吃顺口 |
| 4 | 口味表里没有这件商品的商品行 | `untried` | 尚未尝过 |
| — | 都不成立 | `None` | 不写 |

「卖它的这家店」是这一行显示的分店，即 `project_goods_row` 经 `quote_goods` 选中的 `store_id`；不可下单、快递和即时到账的行
`store_id` 为空，跳过第 2 步。饮料按「文字的唯一出处」的表写「喝」。

机器行的结论代码由 `simulation_engine/body/palate.py` 的 `goods_palate(agent, catalog, row, now)` 算出（代码见「口味规则与口味表」「读写口味表」），读的是这一行的 `goods_id`、`store_id` 与 `category`，按上表依次判断，只读换算，不写口味表。

#### 什么时候附加

短语只在子会话交卷之后、引擎把结果交还人物时附加，一共两处，共用一个构造函数：

```python
def answer_goods_rows(inputs: EnvironmentInputs, state: WorldState, origin: int | tuple[int, str],
                      goods_ids: Sequence[str], scoped_app_id: str | None) -> list[dict[str, Any]]:
    """@brief 交还人物的商品行：逐件 project_goods_row，再按口味表只读写上胃口结论 palate；搜索完结与个人助手卡片共用。"""
    agent = state.agents[origin if isinstance(origin, int) else origin[0]]
    rows = [project_goods_row(inputs, state, origin, goods_id, scoped_app_id) for goods_id in goods_ids]
    return [{**row, "palate": goods_palate(agent, inputs.catalog, row, state.current_time)} for row in rows]
```

它放在 [`search_activity.py`](../../../src/worldmock/simulation_engine/activities/search/search_activity.py)（完结模块，不在子会话视图
模块 `search_catalog.py` 里）。`_apply_one_search` 用
`answer_goods_rows(context.inputs, staged, activity.agent_id, outcome.goods_ids, activity.data.get("app_id"))` 取代原来的列表推导；
[`assistant_activity.py`](../../../src/worldmock/simulation_engine/activities/assistant/assistant_activity.py) 的 `_apply_one_assistant`
用 `answer_goods_rows(context.inputs, staged, (activity.agent_id, anchor_id), outcome.referenced_goods_ids, None)`。

`project_goods_row` 不改，也不得加短语：子会话的 `search_goods`、`inspect_goods_offers` 回执出自它。机器行多的 `palate` 是结论代码或
`None`，在完结那一秒算好存进 `activity.data["answer"]["goods_rows"]`；之后进度层、挂起恢复载荷 `resume_result_payload["search"]`
与 `["assistant"]`、导出都读存下的值，不在观察时重算，所以同一份答案读多少次都一样，人物看到的是交还那一刻的胃口。

[`search_projection.py`](../../../src/worldmock/simulation_engine/observation/layers/search_projection.py) 的 `public_goods_row(row)`
在 `product` 之后写公开键 `palate`：

```python
    item: dict[str, Any] = {"product": row["name"]}
    if row["palate"] is not None:
        item["palate"] = palate_words(PALATE_ROW_PHRASES[row["palate"]], row["category"])
    item.update({"route": ROUTE_NAMES.get(row.get("fulfillment")), "store": store})
```

其余键与次序不变。读 `row["palate"]` 不用 `.get`：交还人物的每一行都出自 `answer_goods_rows`。`assistant_details` 与
`search_details` 共用 `public_goods_row`，所以搜索结果行与个人助手卡片同一写法；地点行与地点卡片不写短语。

`_SEARCH_ROW` 加可选键 `"palate": {"enum": list(palate_variants(PALATE_ROW_PHRASES))}`，`optional=("rating", "palate")`；
`_SEARCH_ANSWERED` 与 `_ASSISTANT_ANSWERED` 照旧共用 `_SEARCH_ROW`。

#### 不进子会话

| 子会话读到的 | 带不带短语 |
| --- | --- |
| 搜索子会话的系统消息、用户消息、`search_goods`、`inspect_goods_offers`、`search_places` 回执 | 不带：行出自 `project_goods_row`，人设、记忆、口味表都不进搜索子会话 |
| 个人助手的三个目录工具回执 | 不带：同上 |
| 个人助手首条消息的 `environment` | 不带：`_environment_snapshot` 只取四项体感 |
| 个人助手 `query_memories` 读到的今天条目全文 | 「当时查到」「当时咨询」由 `format_card_lines` 逐字段写名称、价格与「当时不可买」，不写短语，`format_card_lines` 不改；收货品质行与结束行的半句是人物自己的记录，会出现，它们与七个结果行短语没有一个相同 |
| 个人助手首条消息的 `persona` | 卡片文本里有人设口味的两句话，那是人设，不是结果行短语 |
| 个人助手 `query_footprints` 的消费明细 | 不带：`footprint_queries._build_purchase_item` 逐字段列出，不加胃口结论 |

### 收货句与做完那一行的半句

#### 结论从哪来

一份吃下去时，引擎按这一份之前换算到此刻的存量定出结论并登记在事件上（规则见「口味规则与口味表」）：收货依次是这样东西腻
（`fatigued`）、这家店腻（`store_fatigued`，只有到店与外卖有商铺行）、这样东西顺口且这份品质不是「坏」（`familiar`，快递取件与
即时到账没有品质，按「中」计，总算不是「坏」），否则为 `None`；在地点做完供餐的事只看那件事自己（用了食材包是那件食材包商品的
商品行，没用是那件事的行），没有商铺也没有品质，结论只会是 `fatigued`、`familiar` 或 `None`。显示一侧只读事件上的
`palate["verdict"]`，从不读口味表现状，所以条目文字只依赖事件。

结论为 `None` 时不加半句，事件上也没有放松需要那一笔；半句与那一笔出自同一个结论。

#### 收货句

[`settled_text.py`](../../../src/worldmock/simulation_engine/observation/wording/settled_text.py) 新增：

```python
def receipt_palate(data: Mapping[str, Any]) -> dict[str, str]:
    """@brief 一条收货事件的胃口半句：食品、零食、饮料的收货结论不为空时为 {"palate": 半句}（饮料把「吃」换成「喝」），
    其余为空字典；读的是收货事件上登记的结论，不读口味表。"""
    if data["category"] not in FOOD_GOODS_CATEGORIES or data["palate"] is None:
        return {}
    return {"palate": palate_words(PALATE_TAILS[data["palate"]["verdict"]], data["category"])}
```

`receipt_fields(catalog, data)` 不变，仍只给 `store`、`product`、`quality`：它同时服务已核验经历的 `received` 事实，那里没有
胃口结论。`receipt_phrase(fields)` 改成有 `palate` 时接在品质之后：

```python
def receipt_phrase(fields: Mapping[str, str]) -> str:
    """@brief 从同一份公开收货事实生成核验文字；带胃口半句时接在品质之后。"""
    tail = f"，{fields['palate']}" if "palate" in fields else ""
    return f"{fields['store']} · {fields['product']}：这份品质{fields['quality']}{tail}"
```

`palate` 是进度层 `receipt` 记录的可选键（Schema 写明），所以这里按键在不在判断。

| 读者 | 改法 | 人物看到的例子 |
| --- | --- | --- |
| 进度层 `receipt` 记录（[`progress_layer.py`](../../../src/worldmock/simulation_engine/observation/layers/progress_layer.py) `_world_records`） | 记录写成 `{"occurred_at", "type": "receipt", **receipt_fields(context.catalog, event.data), **receipt_palate(event.data)}` | `{"occurred_at":"2026-01-07T12:20:00+08:00","type":"receipt","store":"程家小吃城","product":"牛肉汤（中）微辣+烧饼2个套餐","quality":"好","palate":"连着吃有些腻了"}` |
| 进度层浓缩行 `record_lines` | 代码不改：`receipt_phrase(record)` 随记录带出半句 | 「12:20 程家小吃城 · 牛肉汤（中）微辣+烧饼2个套餐：这份品质好，连着吃有些腻了」 |
| 今天条目收货品质行（[`entries.py`](../../../src/worldmock/simulation_engine/observation/memory/entries.py) `_receipt_line`） | `receipt_phrase({**receipt_fields(scope.book.catalog, event.data), **receipt_palate(event.data)})`，前面照旧接〈时刻前缀〉；短句、完整行、去标题行三种文字相同 | 「程家小吃城 · 牛肉汤（中）微辣+烧饼2个套餐：这份品质好，还是吃惯的老味道」「四季便利 · 柠檬茶：这份品质中，连着喝有些腻了」「四季便利 · 饭团：这份品质好，这家店连着吃有些腻了」 |
| 已核验经历句 `experience_sentence`、`MEMORY.md` 已核验经历 `_fact_line`、零点计划输入 | 不改：`received` 事实不带胃口结论 | 「12:20 程家小吃城 · 牛肉汤（中）微辣+烧饼2个套餐：这份品质好」 |

`PROGRESS_LAYER_SCHEMA` 的收货记录改成
`_record("receipt", {"store": _TEXT, "product": _TEXT, "quality": {...}, "palate": {"enum": list(palate_variants(PALATE_TAILS))}}, optional=("palate",))`。

收货品质行与进度层 `receipt` 记录只在到店与外卖（事件带 `quality`）时有，这是现行规则。快递取件与即时到账的收货照样定结论、
结算那一笔、写口味表，但人物看到的收货文字里本来就没有它们的收货品质行，本章不新增行；它们只通过之后的环境层清单与结果行
短语显现。

#### 做完供餐的事那一行

做完供餐的事的结论在那一秒的 `activity_progress` 事件里。今天条目的结束行由活动的终态快照写成，所以要从事件按活动取出这些结论。
`settled_text.py` 紧挨 `app_progress` 新增一个可分批的纯函数：

```python
def meal_palates(events: Iterable[Event],
                 previous: Mapping[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """@brief 从本人 activity_progress 读做完供餐的事时登记的胃口结论：活动身份 → 结论序列（按完成先后，不含空结论）；
    分批读与一次读完结果相同。"""
    meals = dict(previous)
    for event in events:
        if event.event_type != "activity_progress" or "content" not in event.data:
            continue
        effects = event.data["content"]["completion_effects"]
        if effects is not None and effects["palate"] is not None:
            meals[event.activity_id] = (*meals.get(event.activity_id, ()), effects["palate"]["verdict"])
    return meals
```

`entries.py` 的改动：

| 位置 | 改动 |
| --- | --- |
| `AgentEvents` | 新字段 `meal_palates: dict[str, tuple[str, ...]] = field(default_factory=dict)`，注释「活动身份 → 这项活动里各次做完供餐的事登记的胃口结论」 |
| `agent_events` | 在 `cached.app_progress = ...` 旁加 `cached.meal_palates = meal_palates(fresh["activity_progress"], cached.meal_palates)` |
| 新私有函数 `_meal_tail(scope: _Scope, activity_id: str) -> str` | `verdicts = dict.fromkeys(scope.cached.meal_palates.get(activity_id, ()))`，`return "".join(f"，{PALATE_TAILS[verdict]}" for verdict in verdicts)`：各次结论按先后、相同的只写一次 |
| `_ending_line` | 结尾段由〈食材段〉改为〈食材段〉+ `_meal_tail(scope, activity.activity_id)`，短句、完整行、去标题行三种文字都接，次序固定为〈标题段〉〈食材段〉〈胃口段〉 |

结束行的例子：「做饭 18:00–19:00，用1月5日收到的扑克牌，连着吃有些腻了」「做早餐 07:00–07:30，还是吃惯的老味道」
「做饭 11:30–12:40，《备菜做饭》《吃饭》《洗碗收拾厨房》，用10月10日收到的板栗烧鸡配清炒娃娃菜一人份食材包，连着吃有些腻了」。

| 情形 | 结束行 |
| --- | --- |
| 系列在中途一集供餐，后面的集照常做完或被提前结束 | 供餐那一集做完时登记了结论，所以结束行照样带半句 |
| 供餐的那一集之前就被提前结束，或运行截止时没做完 | 没有完成效果，也就没有结论，没有半句 |
| 一项活动里做完两次供餐的事 | 两个结论按先后各写一次，相同的只写一次 |
| 跨过零点才结束的活动 | 结束行在结束那天的条目里，半句随它进那一天的条目与日记 |
| 只有放松或社交缓解、没有 `food` 的完成效果 | 结论为 `None`，没有半句 |

做完那一行只指今天条目的结束行。进度层终结结果的 `contents` 行（`result_projection._done_contents`）与零点计划输入的结束句
`activity_sentence` 不加半句，代码不改。

条目文字只依赖窗口上界以内的事件：一项活动结束之后不会再有它的进度事件，所以结束行读到的结论在结束事件之前都已写下。
`meal_palates` 分批读与一次读完相同，换新的存储对象从头读，恢复与重新打开存储后条目逐字节相同。

今天条目每条 120 字的取舍照旧：半句是核验行的一部分，规则 B 截断时短句可能在「…」处截掉半句；条目全文 `entry_full` 总是写
全部完整行，所以零点日回顾的输入里半句一定完整。

### 人设层的两句话

两个档位各写成一句固定的话，逐字取提案「人设新增两个档位」表的格子。唯一出处是
[`persona_text.py`](../../../src/worldmock/configuration/persona/persona_text.py)（与 `INTIMACY_LEVELS` 同处），人设层与卡片文本都从这里取：

```python
#: 重样厌倦度四档各自的一句话（人设层 tastes.repeat_fatigue 与卡片文本共用；docs/design/06-agent.md「人物身份与画像」）。
REPEAT_FATIGUE_TEXTS = MappingProxyType({
    "none": "天天吃也不腻",
    "low": "连吃两天，只在吃完当晚不想再吃同款；连吃四天，第五天中午还腻，歇一天就好",
    "medium": "吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好",
    "high": "吃一顿，第二天还腻；连吃两天，后面两天都腻",
})
#: 熟店依恋度四档各自的一句话（人设层 tastes.familiar_attachment 与卡片文本共用）。
FAMILIAR_ATTACHMENT_TEXTS = MappingProxyType({
    "none": "吃多少回都不算常吃的",
    "low": "一两天吃一回、每回品质都好，吃上八九回才算常吃；一周只吃一回养不成",
    "medium": "每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月",
    "high": "品质好的吃上两回就认准；连吃十天后停下，大约还记五十天",
})
```

| 位置 | 改动 | 渲染 |
| --- | --- | --- |
| 人设层 [`life_persona.py`](../../../src/worldmock/agents/prompt/life_persona.py) `_card_fields` | `tastes` 的键依次为 `content_genres`、`food_preferences`、`media`、`repeat_fatigue`、`familiar_attachment`；后两键是 `REPEAT_FATIGUE_TEXTS[card.tastes.repeat_fatigue]`、`FAMILIAR_ATTACHMENT_TEXTS[card.tastes.familiar_attachment]` | `"tastes":{"content_genres":["悬疑","纪录片"],"food_preferences":["川菜","面食"],"media":["长视频","短视频"],"repeat_fatigue":"吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好","familiar_attachment":"每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月"}` |
| 卡片文本 `render_card` | 在口味行 `_taste_line(card)` 之后加一行 `_repeat_line(card)`：`f"同一样东西：{REPEAT_FATIGUE_TEXTS[...]}。{FAMILIAR_ATTACHMENT_TEXTS[...]}。"`，应对行顺延 | 「同一样东西：吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好。每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月。」 |
| `_TASTES` Schema | 五键闭合对象：三个数组照旧，加 `"repeat_fatigue": {"enum": list(REPEAT_FATIGUE_TEXTS.values())}` 与 `"familiar_attachment": {"enum": list(FAMILIAR_ATTACHMENT_TEXTS.values())}` | — |

档位代码 `none`、`low`、`medium`、`high` 只在人物声明、运行档案的 `persona_card_struct` 里，从不进任何提示层；
人物从第一天起就从人设层知道自己是哪类人。卡片文本多的这一行有 21 到 67 个汉字（`none`/`none` 最少，`low`/`low` 最多），
计入加载时检查的 600 汉字上限；人设层派生字段里的这两句同样出现在卡片文本里，「人设层的汉字数不会比卡片文本多」照旧成立。
卡片文本也是 `MEMORY.md` 的「身份」段、日回顾的「人物卡片」输入和个人助手的 `persona`，这三处随之带上这一行。

### 系统层的一段话

`LIFE_SYSTEM_LAYER["rules"]` 末尾追加一条（下标 22），原文：

> 环境层的 palate 是你此刻的胃口：fatigued 列最近吃腻了的，familiar 列常吃、已经吃顺口的；列的可以是商品、店，也可以是在地点做完能解饿的那件事，喝的也算，两张清单都可以是空的。搜索结果和个人助手给的商品行上可能有一个 palate 短语，收货那一条和做完一顿饭的那一行末尾可能接半句，说连着吃（喝）有些腻了或还是吃（喝）惯的老味道。这些和饿、困一样是身体感觉，按人设层 tastes 里 repeat_fatigue 与 familiar_attachment 写的两句和你最近吃过的东西给出；吃不吃、换不换、怎么评价这家店，仍由你自己定。

追加在末尾，现有二十二条的下标都不动（唤醒措辞对照、记忆规则引用的下标照旧）；启用个人助手时 `ASSISTANT_SYSTEM_RULE`
顺延为第二十四条。`life_system_layer` 的文档串改成「23 条或追加个人助手规则后的 24 条」。这段话不含 `test_system_layer_text.py`
列出的任何退役词，也不含数值。提示指纹 `life_prompt_sha256` 随系统层与上文各处 Schema 的改动一起变。

### 日回顾模板的一句

[`memory_digest.py`](../../../src/worldmock/simulation_engine/evidence/memory_digest.py) 的 `DAY_DIGEST_PROMPT` 在
「不替他编没写过的感受；」之后插入：

> 核验里收货或做完一顿饭的那一行末尾若有半句说连着吃（喝）有些腻了、这家店连着吃（喝）有些腻了或还是吃（喝）惯的老味道，那是他当时的胃口，照实写进日记，这不算拿别的日子作比较；

其余逐字不变。插入处之后紧接原文「字数紧时先省经过的细节，感受和看法留着。」。`DAY_DIGEST_ASSISTANT_PROMPT` 的替换锚句
「「当时查到」是他当时查询看到的结果，」不受影响，启用个人助手的日回顾模板同样带这一句。月回顾与年回顾模板不改。

### 一路传到日记与近三天

| 一环 | 机制 | 是否新增 |
| --- | --- | --- |
| 吃下去那一秒 | 结论登记在收货事件或完成效果证据上 | 「写入点」 |
| 下一次观察 | 进度层 `receipt` 记录带 `palate`；环境层清单反映这一份 | 本章 |
| 这次决策的条目发布后 | 今天条目的收货品质行或结束行带〈胃口段〉，经 `今天_append` 差量交给人物 | 本章（行的写法） |
| 当天检索 | `search_memory` 查「今天」读条目全文，半句在完整行里 | 现有机制 |
| 零点 | 日回顾输入是那天各条目的全文（`entry_full` 的完整行），饮食类的行带着半句；模板要求照实写进日记 | 本章（模板一句） |
| 之后三天 | 记忆层「近三天」饮食类列这三天的日回顾正文 | 现有机制 |
| 更早 | `search_memory` 查到的往日回顾，月回顾与年回顾由日回顾整理 | 现有机制 |

收货品质行按商品归类，食品、零食与饮料归饮食；供餐的事的结束行按活动归类，供餐单元归饮食；所以半句进的是饮食那一段日记。

### 不泄漏数值

| 层 | 人物看到的 | 不出现的 |
| --- | --- | --- |
| 环境层 | `palate` 两张名称清单 | 存量、换算后的数、两条线、上次进食时刻、行类与行键 |
| 进度层、今天条目、日回顾输入 | 结果行短语、半句 | 结论代码（`fatigued`、`store_fatigued`、`familiar`、`untried`）、事件上的 `provided`、`applied` |
| 人设层、卡片文本 | 两句固定的话 | 档位代码与每份加多少 |
| 系统层 | 一段说明 | 任何数值 |

结论代码只在机器行与事件里，公开投影都把它换成文字；口味表字段从不被任何层投影。

### 重放、恢复与失败

| 情形 | 行为 |
| --- | --- |
| 同一时刻观察多次、沙盒重算 | 只读换算，世界规范 JSON 不变，清单相同 |
| 从检查点恢复、分支 | 口味表随世界检查点恢复，同一时刻算出同一清单；`last_observed_layers` 随日会话恢复，下一次差量按它比对 |
| 搜索、个人助手的挂起与恢复 | 短语在完结那一秒存进活动快照，恢复后读存下的值 |
| 重新打开存储 | 今天条目从事件重建，`meal_palates` 与 `receipt_palate` 只读事件，逐字节相同 |
| 已有运行 | 代码身份与规则版本都变，不能恢复或重放，不写迁移 |

本章不新增错误码。读取一律直接取键：收货事件的 `data["palate"]`、完成效果的 `["palate"]` 由「人物声明、版本、记录与导出」的证据合同保证在场，
形状不合规的事件在观察路径上先被现有合同检查以 `IntegrityError("Activity completion effects must use the current location completion contract")`
拒绝，导出认证以 `IntegrityError("Goods receipt palate disagrees with its order or source")` 拒绝。人设卡片文本加了一行后超出
600 汉字的人物声明，照旧在加载时以 `PERSONA_INVALID` 与
`persona card render exceeds budget: N hanzi > 600 (input-side problem, not truncated)` 拒绝。

## 搜索候选次序

[提案](PROPOSAL.md)「搜索候选不再按单价排」的裁决是纯打散。本章只改 `search_goods` 回执里候选商品的先后。这个回执只有搜索子会话和个人助手子会话读得到。交还人物的结果行仍按子会话交卷时 `goods_ids` 的次序排列，至多 20 行。人物看到的任何文字都不改；搜索子会话的系统层、用户消息和工具说明也都不改，所以 `search_prompt_sha256` 与 `search_tool_schema_sha256` 不变。

### 规则

| 项 | 规则 |
| --- | --- |
| 分组 | 此刻可下单的候选（行上 `available` 为真）排在前面，不可下单的排在后面，与现在相同 |
| 组内 | 每件通过全部筛选的候选取随机键 `search-order:{action_id}:{goods_id}` 那条流的第一个 `random()`，同一组之内按这个数升序 |
| 平局 | 两件候选抽到的数相同时按 `goods_id` 升序，所以次序总是一个全序 |
| 键里的 `action_id` | 搜索时是开始这次 `search_world` 搜索的那条动作，也就是搜索活动的 `origin_action_id`；个人助手查商品时是开始这次 `ask_assistant` 咨询的那条动作，也就是个人助手活动的 `origin_action_id` |
| 不读的东西 | 单价、商铺评分、人设、记忆、口味表、余额、时刻和世界版本都不进次序。次序只取决于运行的 `random_state`、这次搜索的 `action_id`、商品身份和这一行可不可下单 |
| 想要便宜的 | 人物在 `search_world` 的 `query` 里写预算，现有说明已经写着「想找的商品特征、预算或同城地点说明。」。子会话再用 `search_goods` 现有的 `max_price_yuan`（「单价上限（元），不限写 null。」）筛选。两段说明一字不改 |
| 不动的 | `search_places` 仍按（最短路距离，`location_id`）排；`inspect_goods_offers` 仍按请求里 `goods_ids` 的次序返回；人物经 `lookup_targets` 按名称检索的商品目标清单（[`discovery.product_rows`](../../../src/worldmock/simulation_engine/observation/targets/discovery.py)，只列名称、不带价格）次序不变；下单后的选店规则（[`purchase_offers.quote_goods`](../../../src/worldmock/simulation_engine/commerce/purchase/purchase_offers.py) 按（总价款和配送费，最短距离，店铺身份）取最小）不变 |

随机键就这样变成排序键。[`random_stream(random_state, key)`](../../../src/worldmock/foundation/randomness.py) 用 `sha256(f"{random_state}:{key}")` 的前八字节给一个标准库 `random.Random` 播种，不推进世界随机态。每件候选各开一条流，只取第一个 `random()`。行的排序键是三元组 `(not row["available"], draw, goods_id)`，再升序排列。`random_state` 在建世界时由种子算出，整次运行不变，并随检查点持久化。`action_id` 存在活动上。所以同一件商品在同一次搜索里抽到的数永远相同，而它不读筛选条件、页码、调用次数和时刻。

| 调用方 | 绑定视图的位置 | `SearchTaskSpec.action_id` 的来源 |
| --- | --- | --- |
| 搜索子会话 | [`search_activity.build_search_task`](../../../src/worldmock/simulation_engine/activities/search/search_activity.py) 构造 `SearchCatalogView(inputs, state, spec)` | `activity.origin_action_id`，即受理 `search_world` 的动作身份 |
| 个人助手子会话 | [`AssistantContextView.__init__`](../../../src/worldmock/simulation_engine/activities/assistant/assistant_context.py) 经 `_catalog_spec_for_assistant` 构造 `SearchCatalogView` | `AssistantTaskSpec.action_id`，由 `build_assistant_task` 取 `activity.origin_action_id`，即受理 `ask_assistant` 的动作身份 |

两处已经是全部 `SearchCatalogView` 的构造点，两处的 `action_id` 都已经是上表的身份，所以搜索次序在个人助手这一侧没有代码改动（`assistant_context.py` 另有「写入点」里 `agent_events` 两个参数的改动）。

### 代码改动

只改 [`src/worldmock/simulation_engine/activities/search/search_catalog.py`](../../../src/worldmock/simulation_engine/activities/search/search_catalog.py)：

1. 导入 `from worldmock.foundation.randomness import random_stream`。这条边是模拟引擎到基础模块，导入图允许。
2. 紧接 `_matching_goods_rows` 之后新增私有函数。随机键的字符串只在这里出现一次：

   ```python
   def _search_order_draw(random_state: str, action_id: str, goods_id: str) -> float:
       """@brief 这次搜索里一件候选商品的打散值：随机键 search-order:{action_id}:{goods_id} 那条流的第一个 random()。"""
       return random_stream(random_state, f"search-order:{action_id}:{goods_id}").random()
   ```

3. `_matching_goods_rows(inputs, state, task, filters)` 的签名和筛选次序都不变，只改排序键与文档串。现在的第 210 行是

   ```python
           rows.append(((not row["available"], row["price_fen"], goods_id), row))
   ```

   改为两行，放在 `open_only` 那一次 `continue` 之后，所以只为留下的候选抽数：

   ```python
           draw = _search_order_draw(state.random_state, task.action_id, goods_id)
           rows.append(((not row["available"], draw, goods_id), row))
   ```

   返回语句 `return [row for _, row in sorted(rows, key=lambda item: item[0])]` 不变。文档串改为 `"""@brief 筛选商品候选并附带可用报价概览：可下单的在前，同一组内按本次搜索的随机键 search-order 打散。"""`。函数从 31 行变成 32 行，没有一行超过 120 字符。

`SearchCatalogView.search_goods` 里的分页行 `page = rows[req.offset:req.offset + req.limit]` 一字不动，变异台账仍锚在它上面。下列内容都不改：`project_goods_row`、`inspect_goods_offers`、`search_places`、`_matching_place_rows`、`validate_fact_ids`、`validate_submission`、`search_scope_counts`、`search_turn_budget`、`assistant_context._catalog_spec_for_assistant`、`search_prompt.py`、`assistant_prompt.py`、`state/interaction/search_requests.py` 与 `state/interaction/requests.py`。

### `search_goods` 的处理次序

```mermaid
flowchart TD
    Req["SearchGoodsRequest 校验通过"] --> Resolve["规整 app 与 store 筛选；任一未命中返回空表"]
    Resolve --> Each["按 sorted(catalog.goods) 逐件枚举"]
    Each --> Filters["作用域、app、store、品类、单价上限 max_price_yuan、关键词"]
    Filters -->|"不满足"| Each
    Filters -->|"满足"| Row["project_goods_row 生成报价行"]
    Row --> Open{"open_only 且此刻不可下单"}
    Open -->|"是"| Each
    Open -->|"否"| Draw["draw = random_stream(random_state, search-order:action_id:goods_id).random()"]
    Draw --> Key["排序键 (not available, draw, goods_id)"]
    Key --> Each
    Each -->|"枚举完"| Sort["升序排序"]
    Sort --> Page["按 offset 与 limit 切出这一页，回执 total、has_more、next_offset、items"]
```

### 稳定、重放与恢复

- **同一次搜索之内**：子会话里的每次 `search_goods` 都打到同一个视图，视图绑定同一个世界快照和同一个 `action_id`。所以每件候选的分组和抽到的数在各次调用之间都相同。翻页切的是同一张全序表，各页并起来恰好是全部候选、没有重复。换筛选条件只会去掉一些候选，留下来的商品相对先后不变。同一次个人助手咨询里的各次查询同理。
- **两次搜索之间**：动作身份每次都不同，随机键不同，组内次序就换。
- **恢复**：检查点里有 `random_state` 和搜索活动的 `origin_action_id`。从检查点打开的引擎在 `due_searches()` 时由 `build_search_task` 重建视图，得到同一次序。运行在子会话进行中停下，恢复后重跑的子会话读到的候选次序与停下前相同。
- **重放**：反事实分支沿用检查点的 `random_state` 和活动，干预只改余额。余额不进次序，所以次序相同。
- **已有运行**：生产代码改动会改变代码身份，改动前的运行不能恢复或重放。这是既有约定，没有迁移。

### 失败方式

不新增错误。`random_state` 由 `WorldState` 要求为非空字符串，`SearchTaskSpec.action_id` 由模型要求非空，`goods_id` 来自冻结目录，所以抽数这一步不会失败。现有的失败照旧：`SearchGoodsRequest` 校验失败时，搜索子会话把工具错误回给子模型；app 或店铺名称未命中时返回空表；`SEARCH_FACT_INVALID` 与 `Fact guard rejected search outcome ids` 的判定不受次序影响。

## 人物声明、版本、记录与导出

本章落地[提案](PROPOSAL.md)「人设新增两个档位」、「吃腻、吃顺口对放松需要的影响」的「记录」一条、「落地边界」里配置、状态与序列化、
记录引擎、用户手册四行，以及其后的版本与数据集两段。设计正文与手册的逐字改法在「设计文档改动」；本章写代码、
数据形状、拒绝行为与夹具，两处说法完全一致。口味规则本身（两个半衰期、四档数值、两条线、胃口结论怎样定、
那一笔的数额）归「口味规则与口味表」，所用的食材包怎样写入与读出归「写入点」，人物看到的文字归「人物看到什么」；本章只定它们存在哪里、
记成什么样、怎样被核验。

```mermaid
flowchart LR
    Toml["personas/*.toml：tastes 多两个必填档位"] --> Load["加载：四档闭集、必填、600 汉字"]
    Load --> Frozen["冻结人设：档位只在这里，不进世界与清单"]
    Frozen -->|"结算时读"| Settle["收货与做完供餐的事"]
    Settle --> World["世界：taste_table、kit_resets、活动 kit（WORLD 20）"]
    Settle --> Event["goods_received.palate、completion_effects.palate、分录 palate:verdict"]
    Event --> Export["导出 12：收货行带 palate，活动行带 kit"]
    Export --> Check["认证：出现性、行与事件相等、形状、这家店腻了只在有店时"]
```

### 人物声明的两个档位

**四档类型的唯一归处。** 提案说两个档位「取值沿用内容缓解已经在用的四档」。这个字面量今天是
[`resource_engine/catalog/models.py`](../../../src/worldmock/resource_engine/catalog/models.py) 第 31 行的 `ReliefLevel`；人物声明
所在的 [`configuration/inputs/models.py`](../../../src/worldmock/configuration/inputs/models.py) 是导入图的基础模块，只能导入基础模块，
不能从 `resource_engine` 导入。所以 `ReliefLevel` 原名原值搬到基础模块
[`exchange_engine/definitions/types.py`](../../../src/worldmock/exchange_engine/definitions/types.py)（已是 `GoodsCategory`、`GoodsQuality`
的家），目录模型改为从这里导入、删掉自己的定义：

```python
# exchange_engine/definitions/types.py
"""@brief 商品的固定品类、公开名称、收货品质与胃口结论，以及内容缓解与口味共用的四档档位。"""

#: 四档档位：内容的放松与社交缓解（目录内容行），以及人物声明口味里的重样厌倦度与熟店依恋度。
ReliefLevel = Literal["none", "low", "medium", "high"]
```

```python
# resource_engine/catalog/models.py：删掉 ReliefLevel 的定义，第 16 行改为
from worldmock.exchange_engine.definitions.types import GoodsCategory, ReliefLevel
```

**声明模型。** `Tastes` 在三个数组之后加两个必填字段，没有缺省值；`PersonaConfig` 的结构号升到 4：

```python
class Tastes(InputModel):
    """@brief 人物卡片的口味：内容题材、饮食喜好、常用媒介三个数组（都可以为空），以及重样厌倦度与熟店依恋度
    两个四档档位（必填，没有缺省值）。"""

    content_genres: Array[NonBlankText] = Field(max_length=6)
    food_preferences: Array[NonBlankText] = Field(max_length=6)
    media: Array[NonBlankText] = Field(max_length=4)
    #: 重样厌倦度：同一样东西吃多了多快觉得腻；每档的数值见 docs/design/02-exchange-engine.md「吃腻与吃顺口」。
    repeat_fatigue: ReliefLevel
    #: 熟店依恋度：同一样东西多快吃成常吃顺口的；每档的数值见同一节。
    familiar_attachment: ReliefLevel

class PersonaConfig(InputModel):
    ...
    schema_version: Literal[4]
```

`InputModel` 是严格模式，字面量只收这四个字符串：`"mid"`、`"None"`、`"HIGH"`、`""`、`2`、`true` 都以 `literal_error` 拒绝。
没有任何合理性检查、没有缺省值、不从别的字段推出档位，这是所有者对数据集输入的一贯要求。

**拒绝行为。** 解析入口不变：[`configuration/inputs/environment.py`](../../../src/worldmock/configuration/inputs/environment.py)
`_parse_persona_entry` 调 `PersonaConfig.model_validate`，失败交 `_persona_reason` 写原因，登记码 `PERSONA_INVALID`，`path` 是
`personas/<文件名>.toml`，一次只报第一处。不加新代码，原因由现有规则生成（已用锁定解释器核对 pydantic 的原文）：

| 情形 | `reason` |
| --- | --- |
| 旧文件写 `schema_version = 3`（或 1、2） | `schema_version: Input should be 4`；结构号是第一个字段，所以旧文件先看到的就是这一条 |
| 版本写对、`[tastes]` 里没写 `repeat_fatigue` | `tastes.repeat_fatigue is required`；两项都没写时先报这一项（字段次序） |
| 没写 `familiar_attachment` | `tastes.familiar_attachment is required` |
| 写了四档以外的值（别的词、大小写不同、空串、数字、布尔） | `tastes.repeat_fatigue: Input should be 'none', 'low', 'medium' or 'high'`（另一项写 `tastes.familiar_attachment`） |
| 把档位写在顶层而不是 `[tastes]` 里 | `tastes.repeat_fatigue is required`：pydantic 先按字段次序报缺的字段，多出的顶层键排在最后（已用锁定解释器核对） |
| 档位都合格、卡片文本超过 600 汉字 | `persona card render exceeds budget: <汉字数> hanzi > 600 (input-side problem, not truncated)` |

`worldmock validate` 输出同一条 `{path, code, reason}`；`run`、`resume`、`replay` 在创建或打开运行资产之前同样拒绝。

**档位只在冻结的人设里。** 两个档位不存进世界、检查点或运行清单（[状态与序列化](../../design/09-io-formats.md)「输入与模型身份」
「清单不保存由人物卡片换算出的数值」）。写口味表的两处结算从 `context.persona_by_id[agent_id].tastes` 读；只读换算只看存量与两条线，
不读档位。新建运行时 `runtime/framework/setup.py::creation_inputs` 把 `persona.model_dump(mode="json")` 与
`persona_card_struct(card)` 原样放进工作区输入，两处都多出 `tastes.repeat_fatigue`、`tastes.familiar_attachment` 两个档位名（字符串，
不是数值），现有「初态与工作区输入不保存口味权重」的守卫照旧成立。

**卡片文本与 600 汉字。** 「人物看到什么」在卡片文本的口味行之后加一行「同一样东西：〈重样厌倦度那一格〉。〈熟店依恋度那一格〉。」。
加载时的预算检查用的是同一个 `render_card`，所以这一行随档位一起计入 600 汉字，加载时就拒绝，不会等到第一次唤醒。这一行
两档都是 `none` 时 21 个汉字，两档都是 `low` 时 67 个汉字（格子本身 6 + 10 到 32 + 30 个汉字，标签「同一样东西」5 个）。

**手册。** [`docs/manual/personas.md`](../../manual/personas.md) 的例子写 `schema_version = 4`，`[tastes]` 里写
`repeat_fatigue = "medium"`、`familiar_attachment = "medium"`；字段表的 `schema_version` 写 `4`，`tastes` 一行写两个档位各取四档之一、
没有缺省值；「关系、习惯与口味」新起几段，内容依次是：两个档位各管什么、必填与拒绝原因；每一档人物读到的那句话链接到
[人物](../../design/06-agent.md)「人物身份与画像」的两个口味档位表，手册不另抄；三类人怎样填（提案「这次改什么，不改什么」的表，表头
第一格写「哪类人」，档位写成 `none`、`low`、`medium`、`high`，其余逐字）；一腻就不吃时的稳定节奏；腻与顺口只是体感，吃到腻的那一份
略增、吃到顺口的略减放松需要；同一家店换着样点也会慢慢腻、比同一样东西慢，按多少算链接到交换引擎；这个档位同时管外卖和家里的饭（用了食材包的按食材包认，没用的按那件事认，附「天天在家
吃同一顿」的表）以及两头只能取一头的限制；卡片文本多出的那一行计入 600 汉字、至多 67 个汉字。逐字文字在「设计文档与用户手册的
改动」一节。

### 版本逐项核对

依据是[状态与序列化](../../design/09-io-formats.md)「单一状态归属」：「一个结构号只守一种结构：字段集合、取值闭集或可接受的取值域
变了才升号，只有取值变了不升号。」逐个核对如下。

| 结构号 | 定义处 | 今天 | 改后 | 理由 |
| --- | --- | :---: | :---: | --- |
| 规则版本 `RULES_VERSION` | `exchange_engine/definitions/constants.py` | 8 | 9 | 收货与做完供餐的事多了一组由规则版本绑定的固定仿真常数（两个半衰期、四档数值、品质权重、商铺系数、两条线、放松需要的两个定额），搜索候选次序改为按随机键打散；提案「落地边界」写明升到 9 |
| 目录格式 `CatalogManifest.format_version` | `resource_engine/catalog/models.py` | 8 | 8 | 提案「环境目录不加任何字段」，目录 JSONL 的字段集合与取值域都不变；清单里只有 `rules_version` 的取值变 |
| 人物声明 `PersonaConfig.schema_version` | `configuration/inputs/models.py` | 3 | 4 | `tastes` 的字段集合多两个必填字段 |
| 运行配置 `RunConfig.schema_version` | 同上 | 5 | 5 | `config.toml` 不加字段 |
| 世界状态 `WORLD_SCHEMA_VERSION` | `state/world/world.py` | 19 | 20 | 人物多 `taste_table`、`kit_resets`，活动多 `kit` |
| 运行清单 `RUN_MANIFEST_SCHEMA_VERSION` | `state/identity.py` | 10 | 10 | 它的注释写「顶层字段集合或 ModelIdentity 结构变化时升级」：顶层字段与 `ModelIdentity` 结构都不变，生活提示指纹与代码身份只是取值变；档位不进清单 |
| 导出清单 `EXPORT_SCHEMA_VERSION` | `recording_engine/export/export.py` | 11 | 12 | 导出工件的字段集合变了：`activities.jsonl` 每一行多 `kit`（活动快照照搬整个 `ActivityState`），`purchases.jsonl` 的食品、零食、饮料收货行多 `palate`，`events.jsonl` 里 `goods_received` 多 `palate`、完成效果对象的成员闭集由三项变四项，搜索与个人助手答案的商品行多 `palate`。这个号的注释本来就把行内形状算进去（「进行中的 interact 活动行带 played_count」「模型响应与失败事件的 request 为 null」都是升号原因），按设计规则升号，旧导出先以 `Export manifest is not a committed supported version` 拒绝，而不是在某条合同检查里才失败 |
| 质量报告 `quality.json` 的 `schema_version` | `recording_engine/reports/quality.py` | 13 | 13 | 键集合不变；食品利用率仍按收货的顶层 `applied/provided` 算，`applied` 的含义不变（见下文） |
| 事件与检查点信封 `schema_version` | `recording_engine/events/models.py` | 1 | 1 | 信封字段不变；事件正文的形状由当前闭集检查与导出号守住 |

复述这些号的句子都按新号改，逐字改法在「设计文档改动」，其中包括下面两处：
[`docs/design/10-runtime.md`](../../design/10-runtime.md) 第 88 行「最新 `WorldState` v19」改为 v20；
[`docs/manual/evaluation.md`](../../manual/evaluation.md) 第 41 行「导出 v11」改为 v12。

代码与测试里钉住版本的地方：

| 版本 | 生产代码 | 测试钉 |
| --- | --- | --- |
| 规则 9 | `constants.py` 的 `RULES_VERSION = 9`；`scripts/freeze_rrs_baseline.py` 与导出认证读同一常数，不改 | `tests/unit/exchange/test_constants.py`（等于 9）；`tests/unit/catalog/test_manifest_version.py`（错号例子里的 9 改 10，`RULES_VERSION == 9`，夹具清单 `(9, 8)`）；`tests/unit/catalog/test_identity.py`、`tests/unit/catalog/test_loader.py`、`tests/system/lifecycle/test_run_manifest.py`、`tests/unit/engineering/test_freeze_rrs_baseline.py` 的合成或夹具值改 9；`tests/unit/catalog/test_dataset_negative_contract.py`、`tests/system/environment/test_validation.py` 的旧号参数补 8；`tests/integration/footprints/test_acs_export.py` 的参数改为 `[5, 6, 7, 8, 10, "9", True]`、断言 9；`tests/integration/runtime/test_environment_identity.py` 的旧号 9 改 8、断言 9；`tests/system/lifecycle/test_complete_day_baseline.py` 的 `("artificial-test", "4", 9)` |
| 人物声明 4 | `PersonaConfig.schema_version: Literal[4]` | `tests/unit/test_environment_inputs.py`（旧版本参数 `[1, 2, 3]`、原因 `Input should be 4`、加载后 `schema_version == 4`）；`tests/system/environment/test_validation.py`（`schema_version = 4` 换成 `= 3` 得到 `schema_version: Input should be 4`） |
| 世界 20 | `world.py` 的 `WORLD_SCHEMA_VERSION = 20` | `tests/integration/life/test_state_serialization.py`、`tests/integration/footprints/test_acs_export.py`（检查点 20）、`tests/unit/runtime/test_decision_round_types.py`、`tests/unit/test_environment_engine_admission.py` |
| 导出 12 | `export.py` 的 `EXPORT_SCHEMA_VERSION = 12`，注释改为下面这句 | `tests/integration/footprints/test_acs_export.py`、`test_assistant_export.py`（三处）、`test_autoplay_export.py`、`test_phone_record_export.py`、`test_search_export.py`、`tests/system/lifecycle/test_complete_day_scripts.py`、`tests/unit/footprints/test_branch_coverage.py` |

`export.py` 的注释改为：

```python
#: 导出清单的结构号：工件是六份，含地点停留；活动种类含搜索与个人助手（assistant），app 使用含个人助手前台执行区间；
#: 进行中的 interact 活动行带 played_count；活动行带所用的食材包 kit；食品、零食与饮料的收货事件、收货行与完成效果证据
#: 带胃口结论 palate；模型响应与失败事件的 request 为 null；顶层带 lineage；结构号不符直接拒绝，不迁移。
EXPORT_SCHEMA_VERSION = 12
```

已有运行在这次改动后不能恢复或重放：代码身份变了，运行清单冻结的规则版本是 8，检查点里的世界是 19，三处任何一处都拒绝；
已有导出通不过认证。这是既有约定，不写迁移、不保留读旧号的分支。

### 状态的序列化

三样新东西都放在基础模块 `state/world/` 里，模拟、记录与人物各包都能导入：口味表 `TasteRow`、`TasteTable` 与 `AgentState.taste_table`（定义见「口味规则与口味表」「口味表的状态模型」），所用的食材包 `KitUse`、`ActivityState.kit` 与 `AgentState.kit_resets`（定义见「写入点」「存下来的食材包」）。`settled_text.py` 里同名的 `KitUse` 数据类删除，「所用的食材包」只有 `state/world/activity.py` 这一个类型。`AgentState` 的新字段依次接在 `lodging_stays` 之后：`kit_resets`、`taste_table`。

**JSON 形状。** 规范 JSON 按键排序，下面只是示意：

```json
"agents": {"1": {
  "kit_resets": {"groceries": {"goods_id": "kit-dinner-braised-pork", "received_at": 1767590000}},
  "taste_table": {
    "contents": {"home-breakfast": {"fatigue_stock": 1.4, "habit_stock": 0.15, "last_eaten_at": 1767570000}},
    "goods": {"beef-noodles": {"fatigue_stock": 1.4, "habit_stock": 0.3, "last_eaten_at": 1767600000}},
    "stores": {"noodle-shop": {"fatigue_stock": 0.7, "habit_stock": 0.15, "last_eaten_at": 1767600000}}
  }
}}
"activities": [{"activity_id": "...", "kind": "interact",
                "kit": {"goods_id": "kit-dinner-braised-pork", "received_at": 1767590000}},
               {"activity_id": "...", "kind": "interact", "kit": {"goods_id": null, "received_at": null}},
               {"activity_id": "...", "kind": "travel", "kit": null}]
```

**约束。**

- 两个存量是 Python 浮点数，`canonical_json` 不收非有限数，`repr` 往返精确，所以从检查点恢复的存量逐位相同。新建世界时
  `taste_table` 三个对象都为空、`kit_resets` 为空对象，`world_setup._initial_agent` 不用改（缺省工厂）。
- 行、表与 `KitUse` 都是冻结值。写入方换新对象（`model_copy(update=...)` 或新建），不原地改已提交世界（自动夹具
  `committed_world_guard` 守着）。把人物 `kit_resets` 里的记录抄进活动时另建一个 `KitUse`，满足 09「同一个对象不同时挂在条目
  与世界的其他字段下」。
- 恢复与写入只做结构检查：上面三个模型的字段闭集、非负有限、商品与时刻成对、`kit_resets` 的值带商品。不按冻结目录核对
  `taste_table`、`kit_resets` 的键与活动 `kit` 的商品：唯一写入方是引擎自己，恢复先要求同一环境身份（目录摘要相同），键不会悬空；人物的
  `content_progress` 也不做这种核对。
- 活动快照（`activity_snapshot`、`progress_snapshot`）是整个 `ActivityState` 的转储，所以每条带快照的事件、截断记录和导出的
  活动行都多一个 `kit` 键，非做饭的活动为 null；今天条目重读快照时按 `ActivityState` 校验，`kit` 一并校验。提示投影不直接转储
  活动字段，`kit` 不进任何提示层（食材包句由 `kit_phrase` 写出，归「写入点」）。

**恢复、重放与分支。** 两样状态随世界进每一个共同检查点，恢复与分支逐值还原；读取（观察、搜索完结、收货句）只做只读换算、
从不写回，所以被观察多少次、在哪一步恢复，结果都与不中断的运行相同。反事实干预只清空 `suspended_loop` 与 `day_session`
（`world/counterfactual.py`），口味表与食材包记录原样保留。结构号 19 的检查点由 `schema_version` 严格字面量拒绝，不读取。

### 事件与导出里的胃口结论

胃口结论与放松需要那一笔只在两种事件上出现：收货事件 `goods_received`，和做完供餐的事那一条 `activity_progress` 的完成效果证据。
两处同一个形状，同一套结论名，同一个分录原因。

**结论闭集的唯一归处。** 放在基础模块 `exchange_engine/definitions/types.py`，口味规则、短语表和记录引擎的认证都从这里取：

```python
#: 一份吃食的胃口结论（docs/design/02-exchange-engine.md「吃腻与吃顺口」）：这样东西腻了、卖它的这家店腻了、吃顺口了。
PalateVerdict = Literal["fatigued", "store_fatigued", "familiar"]
```

饮食三类 `FOOD_GOODS_CATEGORIES`（食品、零食、饮料）由「口味规则与口味表」从 `simulation_engine/observation/memory/categories.py` 搬到同一个
`types.py`；记录引擎不能导入模拟引擎，认证从 `types.py` 取。

**收货事件。** 收到食品、零食或饮料时，四种履约方式都一样，`goods_received.data` 在原有字段上恒带 `palate`；品类是商品
（含食材包）的收货不带这个键。值是：

- `null`：这一份没有胃口结论，收货句末尾不加半句，没有那一笔；
- 或恰为 `{verdict, provided, applied}`：`verdict` 是 `PalateVerdict` 之一，`store_fatigued` 只在有实际卖出商铺的到店与外卖上出现；
  `provided` 是这一笔的定额（腻 0.06，顺口 0.05，数值只维护在交换引擎）；`applied` 是放松需要实际改变的量，到 1 或到 0 为止，
  可以是 0。两个数都记正数，方向由结论定。

`applied` 大于 0 时，这条事件的 `resource_flows` 末尾多一条分录，排在这一份原有效果（食品补能或饮料缓解）的分录之后：

```json
{"resource": "relaxation_need", "owner": "agent:1", "direction": "source", "amount": 0.06, "cause": "palate:verdict"}
```

腻（`fatigued`、`store_fatigued`）是 `source`，顺口（`familiar`）是 `drain`，数额等于 `palate.applied`；`applied` 为 0 时不写分录，
因为分录数额必须为正（`validate_resource_flows`）。原因串 `palate:verdict` 只属于这一笔，不同于收货缓解的 `goods:receipt`、完成效果的
`content:completion` 和服务拒绝、不适脉冲共用的 `relaxation:event`。这一笔直接造分录，不经身体模块的分录缓冲，所以不会漏进
`body_settlement`；它也从不写在 `action_result` 上，屏障合并补加拒绝脉冲时不会把它算进去。

事件顶层的 `provided`、`applied`、`efficiency` 含义不变：`applied` 只等于这一份原有效果登记的分录数额之和，不含胃口那一笔；
质量报告的食品利用率与导出行的 `provided/applied` 都照旧按它读。一份腻着喝的饮料：

```json
{"kind": "goods_received", "goods_id": "lemon-tea", "category": "drink", "provided": 0.1, "applied": 0.1,
 "efficiency": null, "store_id": "store", "quality": "好",
 "palate": {"verdict": "fatigued", "provided": 0.06, "applied": 0.06},
 "resource_flows": [
   {"resource": "relaxation_need", "owner": "agent:1", "direction": "drain", "amount": 0.1, "cause": "goods:receipt"},
   {"resource": "relaxation_need", "owner": "agent:1", "direction": "source", "amount": 0.06, "cause": "palate:verdict"}]}
```

**完成效果证据。** `activity_progress.data.content.completion_effects` 为对象时恰含四个成员：`food`、`relaxation_relief`、
`social_relief` 与 `palate`。`palate` 与收货的同形；`food` 为 null（只有缓解、不是供餐的事）时 `palate` 恒为 null；`food` 不为 null 时
是这一份的结论或 null。供餐的事没有卖出商铺，`verdict` 不会是 `store_fatigued`。这条事件 `resource_flows` 的次序是：`food`、
`relaxation_relief`、`social_relief` 三个成员各自的分录（实得为 0 的不写），然后是胃口那一笔，然后才是这次推进缓冲里的其他分录
（`time_advance.py` 把完成效果的分录整体放在最前，这一笔随完成效果一起）。

```json
"completion_effects": {"food": {"tier": "meal", "provided": 600, "applied": 540.0, "efficiency": 0.9},
                       "relaxation_relief": null, "social_relief": null,
                       "palate": {"verdict": "familiar", "provided": 0.05, "applied": 0.05}}
```

**导出的收货行。** `purchases.jsonl` 的 `receipt` 行沿用来源事件的 `palate`（对象或 null）：饮食收货行有这个键，商品收货行没有。
[`recording_engine/projections/commerce/purchases.py`](../../../src/worldmock/recording_engine/projections/commerce/purchases.py)
`_receipt` 里「有就带」的键元组加一项：

```python
            **{key: event["data"][key] for key in ("store_id", "quality", "palate") if key in event["data"]},
```

导出与认证用同一个投影，`project_purchase_facts(events) != purchases` 的整表比对不改。导出的活动行随快照多 `kit`，搜索与个人助手
答案的商品行多 `palate`（「人物看到什么」），记录引擎对这两处没有读者、没有闭集，不改代码。

**已核验经历不带结论。** `verified-experiences.jsonl` 的 `received` 行、观察里的已核验经历、工作区 `MEMORY.md` 的「已核验经历」和
零点计划输入的「已核验经历」句都不带胃口结论：`experiences.py::_received` 只复制点名的键，闭集 `_KIND_FIELDS` 不变。提案只要求半句
进今天条目与零点日记，整条链路的验收也止于今天条目与日回顾输入。

**写入时刻与次序。** 记录在结算那一刻写一次：收货是原有效果、品质（只到店与外卖）、胃口结论（按这一份吃下去之前的存量）、那一笔
（对着原有效果之后的身体钳位）、写口味表、组收货事件、回调状态重置与食材包重置记录；做完供餐的事是完成效果、胃口结论、那一笔、
写口味表，证据进这一秒的进度事件。完整算法在口味结算与在家做饭两节。

**重放与恢复。** 已送达的订单再处理直接返回空收据（`settle_receipt` 的已送达分支），不再写结论、不再结算那一笔；驿站取件在沙盒与
屏障重放里各算一次，沙盒的环境事件草稿整批丢弃，只提交重放结果；完成效果只在做完的那一秒结算，从检查点恢复后不再结算；分支按
字节复制事件前缀，已写下的结论不重算。人物侧的读者（收货句、做完那一行、零点日记的输入）都读事件上存下的 `verdict`，不读口味表
现状，所以今天条目在恢复后逐字节相同。

### 核验同步

提案「核验同步」指导出认证对收货与完成效果证据的检查。两处随新字段扩展，深度与现有的商铺、品质检查相同：查出现性、行与事件相等、
形状合法，不按分录重算、不复核定额、不重跑口味规则（那等于在记录引擎里再实现一遍规则）。分录与结论是否一致由行为测试断言。

**形状判定的唯一归处。** [`recording_engine/events/models.py`](../../../src/worldmock/recording_engine/events/models.py) 紧挨
`validate_resource_flows` 新增（导入 `get_args` 与 `PalateVerdict`）：

```python
#: 胃口结论证据的键闭集（docs/design/05-recording-engine.md「事件与来源」）。
_PALATE_FIELDS = frozenset({"verdict", "provided", "applied"})

def valid_palate(value: Any, store_sold: bool) -> bool:
    """@brief 一份吃食的胃口结论证据：null，或键恰为 verdict、provided、applied 的对象；verdict 在胃口结论闭集内，
    这家店腻了只在有实际卖出商铺时成立；两个数是有限数（不收布尔），provided 为正，applied 不小于 0、不大于 provided。"""
    if value is None:
        return True
    if not isinstance(value, dict) or set(value) != _PALATE_FIELDS:
        return False
    numbers = (value["provided"], value["applied"])
    if any(isinstance(number, bool) or not isinstance(number, (int, float)) or not math.isfinite(number)
           for number in numbers):
        return False
    return (value["verdict"] in get_args(PalateVerdict) and (store_sold or value["verdict"] != "store_fatigued")
            and value["provided"] > 0 and 0 <= value["applied"] <= value["provided"])
```

**收货认证。** [`recording_engine/validation/invariants.py`](../../../src/worldmock/recording_engine/validation/invariants.py)
`_receipt_invariants` 在 `_receipt_quality(order, data, receipt)` 之后、`_receipt_cause` 之前加一行
`_receipt_palate(order, data, receipt)`，新函数：

```python
def _receipt_palate(order: dict, data: dict, receipt: dict) -> None:
    """@brief 食品、零食、饮料的收货事件与导出行带同一份合法的胃口结论，其余品类都不带；这家店腻了只出现在
    有实际卖出商铺的到店与外卖上。"""
    if order["category"] in FOOD_GOODS_CATEGORIES:
        store_sold = order["fulfillment"] in {"pickup", "delivery"}
        valid = ("palate" in data and "palate" in receipt and data["palate"] == receipt["palate"]
                 and valid_palate(data["palate"], store_sold))
    else:
        valid = "palate" not in data and "palate" not in receipt
    if not valid:
        _LOGGER.error("Goods receipt palate disagrees with its order or source")
        raise IntegrityError("Goods receipt palate disagrees with its order or source")
```

`_receipt_quality` 里被变异台账锚定的 `if order["fulfillment"] in {"station_pickup", "instant"}:` 一字不动。

**完成效果合同。** [`recording_engine/projections/activities/app_usage.py`](../../../src/worldmock/recording_engine/projections/activities/app_usage.py)：
`_COMPLETION_MEMBERS` 仍只登记三个效果成员（键集与档位表），另加对象的键闭集与胃口一条；错误句不变：

```python
#: 完成效果对象的键闭集：三个效果成员加这一份的胃口结论。
_COMPLETION_KEYS = frozenset({*_COMPLETION_MEMBERS, "palate"})

def _validate_completion_effects(content: dict) -> None:
    """@brief 完成效果证据为 null，或是只出现在做完的地点内容上、恰含三个效果成员与胃口结论的对象；每个非空效果成员的
    键恰如合同、tier 在该成员的档位表内；胃口结论在没有补能时为 null。不成立是运行故障。"""
    effects = content["completion_effects"]
    if effects is None:
        return
    if (not isinstance(effects, dict) or set(effects) != _COMPLETION_KEYS or not content["completed"]
            or content["app_id"] is not None
            or not all(_completion_member(effects[name], *_COMPLETION_MEMBERS[name]) for name in _COMPLETION_MEMBERS)
            or not _completion_palate(effects)):
        _invalid_source("Activity completion effects must use the current location completion contract")

def _completion_palate(effects: dict) -> bool:
    """@brief 完成效果的胃口结论：没有补能时为 null；有补能时为 null 或合法证据，供餐的事没有卖出商铺。"""
    return effects["palate"] is None or (effects["food"] is not None and valid_palate(effects["palate"], False))
```

这条合同检查在运行中也执行（观察取已核验经历、导出重建活动、质量报告与认证第二遍读都调 `validate_activity_prefix`），所以证据写错
是运行故障，不只在导出时发现。

**失败一览。** 全部先写英文错误日志再拒绝：

| 情形 | 拒绝 |
| --- | --- |
| 饮食收货的事件或收货行少了 `palate`、两边不相等、形状不合法，商品收货带了 `palate`，快递取件或即时到账写了 `store_fatigued` | `IntegrityError("Goods receipt palate disagrees with its order or source")` |
| 完成效果对象不是恰好四个成员、没有补能却有胃口结论、胃口结论形状不合法或写了 `store_fatigued` | `IntegrityError("Activity completion effects must use the current location completion contract")` |
| 导出清单结构号不是 12 | `IntegrityError("Export manifest is not a committed supported version")` |
| 检查点世界结构号不是 20 | `IntegrityError("Export checkpoint world schema does not match the current code")` |
| 冻结运行清单的规则版本不是 9 | `IntegrityError("Export frozen run manifest or environment identity is invalid")` |
| 世界状态里食材包记录的商品与时刻不成对 | 模型校验器抛 `ValueError("kit goods_id and received_at must both be set or both be null")`，经 pydantic 成为 `ValidationError`；写入与加载检查点都拒绝 |
| 人物 `kit_resets` 的某条没有商品 | 同上，消息是 `kit_resets entries must name the resetting goods` |
| 口味表的存量为负、非有限，或时刻为负，或多出未知键 | pydantic 的 `ValidationError`，写入与加载检查点都拒绝 |

不改的核验：已核验经历（`experiences.py` 的闭集与 `_validate_received_fact`）、`MEMORY.md` 与零点计划的已核验经历句、搜索与个人助手
报价行的 `Fact Guard`（胃口短语在它之后、交还人物时才附加，归「人物看到什么」）、身体结算认证 `_body_settlements`（胃口那一笔不在
`body_settlement` 上）、资金账本（收货不改账户）、质量报告。

### 查看器

查看器代码不改。新键都在事件原始行里，展开一行就能看到；时间线、日历与个人助手卡片的写法都不读收货与完成效果证据，
也不读活动的 `kit`。上下文面板对环境层的说明是一段概述（今天已经没列天气），不逐项列成员，不是必须改的地方。查看器录制样例
`tests/fixtures/viewer-context.json` 因系统层、人设层与环境层变化而在测试阶段重录（见「验收」「测试阶段：基线重冻与查看器样例重录」），这是测试夹具，不是查看器代码。

### 夹具

**人物文件。** 本仓库自带的三份人物文件都改：
[`tests/fixtures/dataset-environment/personas/persona_1.toml`](../../../tests/fixtures/dataset-environment/personas/persona_1.toml)、
[`tests/fixtures/multi-agent-environment/personas/persona_1.toml`](../../../tests/fixtures/multi-agent-environment/personas/persona_1.toml)、
[`tests/fixtures/multi-agent-environment/personas/persona_2.toml`](../../../tests/fixtures/multi-agent-environment/personas/persona_2.toml)。
第一行 `schema_version = 3` 改为 `schema_version = 4`；`[tastes]` 表在 `media = [...]` 那一行之后加两行：

```toml
repeat_fatigue = "none"
familiar_attachment = "none"
```

两份 `persona_1.toml` 保持逐字节相同；只用 LF，不带 BOM（用 Edit 工具或 `write_bytes` 写，不用会写 CRLF 的 `write_text`），改完以
`git ls-files --eol` 核对仍是 `i/lf w/lf`。三份都写 `none`：两档都是 `none` 时每份的厌倦量与习惯量都是 0，存量恒为 0，胃口结论恒为
null，没有那一笔、没有半句、两张清单恒空，现有几百条收货、放松与唤醒序列的断言只因结构变化（`palate` 键、口味表行、卡片多一行、
系统层多一段、搜索行的「尚未尝过」）而改，口味规则的数值行为集中在按用例设档的新测试里（`engine_factory(mutate=...)` 改
`persona["tastes"]`，或 `edit_persona`）。夹具人物吃过的东西照样建行，所以序列化路径仍被整日基线覆盖。复制这两份夹具得到的测试
环境（`meal_environment`、`grocery_environment`、整日基线的副本等）自动带上两项。

**目录清单。** 两份 `tests/fixtures/*/catalog/manifest.json` 的 `rules_version` 改 9，再用
`resource_engine.catalog.identity.refresh_manifest_identity` 重算 `catalog_content_sha256`；目录 JSONL 一字不改，`format_version`
仍是 8，`environment_version` 仍是 `"4"`（夹具环境自己的版本，不随规则升）。脚本已写好并在副本上试跑：
`.work/diet-spec/tools/bump_fixture_manifests.py`，它只改 `rules_version` 并调用 `refresh_manifest_identity`。没有其他目录字节变化时，
刷新后的摘要是 `ce0f41d4c5715e1e5e8f11c5abeda573ccc3b2f3d298ddf2940fef0bb1ab401c`（`dataset-environment`）与
`caff5d2590e92caa9a23e74ebf69d5e69811ab6f0d2bc417708966eb157a1afc`（`multi-agent-environment`）。整日基线的地图摘要只由种子与地点决定，
`test_complete_day_baseline.py` 里两个 `FROZEN_IDENTITY` 不变。

**直接构造口味的测试帮手。** 绕过夹具文件写口味表的地方都补两个档位（写 `"none"`）：`tests/unit/test_input_warnings.py` 的 `_tastes`；
`tests/integration/runtime/test_persona_profile.py` 的 `long_tastes`（卡片多一行 21 个汉字，原因里的汉字数由 751 变为 772）；
`tests/unit/profile/test_textgen.py` 的四处 `Tastes(...)`。`tests/unit/engineering/test_recorded_response_run.py` 的 `PERSONA` 字符串是
不解析的素材字节，`tests/unit/test_environment_inputs.py` 里那份 `schema_version = 3` 的整份内容本来就是故意写错的，两处不改。
`tests/fixtures/dayrun_fidelity_inputs.json` 与 `tests/fixtures/model-client-wire.json` 不被重新生成，也不改。

## 设计文档改动

实现先改设计正文，再改代码。本章逐章列出要改的小节：每一处先引现句（逐字取自基线 `ff0fc27b` 的工作树，行号是当前文件的行号，便于定位），再给改后的写法；新增的内容给出完整正文或精确的提纲。设计文档的链接相对 `docs/design/`，手册的链接相对 `docs/manual/`，照抄进对应文件即可。

口味规则的全部数值（两个半衰期、四档厌倦量与习惯量、品质权重、商铺系数、两条线、放松需要的两个数额）只写在[交换引擎](../../design/02-exchange-engine.md)新增的「吃腻与吃顺口」一节；其余章节只引用这一节，不复写数值。人物看到的全部中文（人设的两句话、环境层胃口、行短语、半句）只写在[人物](../../design/06-agent.md)；逐字的系统层规则与日回顾模板照现行约定只在代码里，设计只写话题。

```mermaid
flowchart TB
    C02["02 交换引擎：口味表规则、全部数值、胃口结论、放松需要的一笔"]
    C08["08 配置：两个必填档位、persona v4、随机键 search-order"]
    C09["09 状态与序列化：taste_table、kit_resets、活动 kit、WORLD v20"]
    C04["04 模拟引擎：收货与做完供餐的事的次序、所用的食材包存下来、搜索次序、行的胃口结论"]
    C05["05 记录引擎：事件上的 palate、分录、不适脉冲上限、核验、EXPORT v12"]
    C06["06 人物：档位两句话、环境层 palate、行短语、半句、系统层与日回顾话题"]
    M["手册：personas.md 两个档位怎么填；resources.md rules_version 9；evaluation.md 导出 12"]
    C08 --> C02
    C02 --> C04
    C09 --> C04
    C04 --> C05
    C04 --> C06
    C02 --> C06
    C06 --> M
```

| 文件 | 改动的小节 | 改动要点 |
| --- | --- | --- |
| `docs/design/02-exchange-engine.md` | 「资源与账户」「放松与社交需要」「收货与费用」，新增「吃腻与吃顺口」 | 新增口味规则与全部数值；改写「喜好由人物形成」与「没有目标进展奖励或其他情绪脉冲」两句的边界 |
| `docs/design/04-simulation-engine.md` | 「世界与请求」「出行、内容与搜索」（含「搜索」「个人助手」）「购买、付款与收货」「回调事务」「原子性与恢复」 | 收货与做完供餐的事的结算次序；所用的食材包改为收到时记下、开始时抄进活动；搜索候选次序；结果行与卡片的胃口结论；差量键加 `palate`；世界版本 20 |
| `docs/design/05-recording-engine.md` | 「事件与来源」「数字足迹」「冻结输入、检查点与分支」「完整导出认证」「运行比对」 | `goods_received.palate` 与完成效果第四个成员；分录 `palate:verdict`；`applied` 的含义；不适脉冲的上限；收货核验；世界 20、导出 12 |
| `docs/design/06-agent.md` | 「人物身份与画像」「提示与工具」「环境层」「进度、待办与记忆」「进度层的下界与带入的记录」「今天条目」「记忆的类别」「日、月、年回顾」「LLM Search Session 与 `Fact Guard`」「个人助手子会话」 | 档位两句话与卡片文本一行；系统层规则 23/24 条与新话题；环境层 `palate`；行短语；半句；日回顾话题 |
| `docs/design/08-configuration.md` | 「职责与边界」「人物声明」「唯一种子与随机键」 | 人物声明 v4、两个必填档位、拒绝原因；随机键 `search-order` |
| `docs/design/09-io-formats.md` | 「单一状态归属」「世界、人物与活动」「输入与模型身份」 | 世界版本 20；`taste_table`、`kit_resets`、活动 `kit`；搜索答案行的 `palate`；档位不进清单 |
| `docs/design/00-overview.md` | 「地图中的消费行为」「算法与工程背书总表」 | 一句口味说明与一行背书 |
| `docs/design/01-architecture.md` | 「检查点、恢复与反事实分支」 | 世界版本 20 |
| `docs/design/03-resource-engine.md` | 「环境目录文件」 | 规则版本 9 |
| `docs/design/07-evaluation.md` | 「输入」 | 导出版本 12 |
| `docs/manual/personas.md` | 「一份完整的例子」「每一栏填什么」「关系、习惯与口味」 | persona v4、两个档位怎么填 |
| `docs/manual/resources.md` | 「目录文件清单与格式铁律」「刷新清单摘要与校验排错」 | `rules_version` 写 9 |
| `docs/manual/evaluation.md` | 「查看原有质量报告」与第 41 行 | 导出版本 12 |
| `docs/manual/runtime.md` | 种子控制的随机流一句 | 加 `search-order` |
| `docs/design/10-runtime.md` | 步序表第 7 步 | 世界版本 20 |

核对过、不改的文件：`docs/INDEX.md` 与 `README.md`（只做导航，没有受影响的版本号或规则句）、`docs/manual/rules.md`（「没有……情绪脉冲」与改写后的交换引擎一致；口味规则的操作说明放在 `personas.md`）、`docs/manual/README.md`。`docs/design/10-runtime.md` 与 `docs/manual/runtime.md` 要改，见本章末尾「其余版本句与种子句」。

### 交换引擎 `docs/design/02-exchange-engine.md`

#### 「资源与账户」

流程图在 `Completion` 一行之后加口味表的结算，并把它接进同一世界事务。

```markdown
现句（第 16 行）：    Completion["地点内容做完时的完成效果"] --> Effect

改为：    Completion["地点内容做完时的完成效果"] --> Effect
    Receipt --> Taste["食品、零食、饮料与供餐的事：口味表与放松需要的一笔"]
    Completion --> Taste
```

```markdown
现句（第 19 行）：    Effect --> Commit

改为：    Effect --> Commit
    Taste --> Commit
```

#### 「放松与社交需要」

```markdown
现句（第 68 行）：同一人物同一秒的服务拒绝只增加一次 0.05 放松需要，分录记在哪见[记录引擎](05-recording-engine.md)「事件与来源」；没有目标进展奖励或其他情绪脉冲。

改为：同一人物同一秒的服务拒绝只增加一次 0.05 放松需要，分录记在哪见[记录引擎](05-recording-engine.md)「事件与来源」。吃到腻或吃到顺口的那一份另有一笔，数额与次序见「吃腻与吃顺口」。除收货与完成效果本身的缓解外，放松需要的事件性变化有三种：服务拒绝、持续不适、吃腻或吃顺口；没有目标进展奖励或其他情绪脉冲。
```

#### 「收货与费用」

```markdown
现句（第 77–78 行）：零食每件提供 200 千卡，食品每件提供 600 千卡；饮料或商品的真实收货减少 0.10 放松需要。付款、到站通知和未收货的商品履约记录不产生这些效果；同一条记录重复收货没有新效果。

改为：零食每件提供 200 千卡，食品每件提供 600 千卡；饮料或商品的真实收货减少 0.10 放松需要。食品、零食与饮料的真实收货另结算一份口味，见「吃腻与吃顺口」。付款、到站通知和未收货的商品履约记录不产生这些效果；同一条记录重复收货没有新效果，也不再写口味表。
```

```markdown
现句（第 82 行）：品质仅描述到手的商品。价格、身体效果和商铺评分均沿用各自的规则，喜好由人物形成。

改为：品质仅描述到手的商品。价格、身体效果和商铺评分均沿用各自的规则；对这一份、这家店好不好的评价由人物形成，重复带来的腻与顺口由引擎按人设给出，见「吃腻与吃顺口」。
```

```markdown
现句（第 86–87 行）：它不花钱，不是收货，不产生订单、通知、回调状态重置和个人事务累计；什么时候算做完见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。

改为：它不花钱，不是收货，不产生订单、通知、回调状态重置和个人事务累计；做完的那一秒另结算一份口味，见「吃腻与吃顺口」；什么时候算做完见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。
```

```markdown
现句（第 100 行）：付款完成当秒即结算收货并应用上述收货热量或放松需要效果（不抽取品质）

改为：付款完成当秒即结算收货并应用上述收货热量或放松需要效果与口味（不抽取品质）
```

#### 新增「吃腻与吃顺口」

放在文件末尾，作为与「收货与费用」同级的 `##` 一节（「收货与费用」之后还有配送与出行的公式表，放成它的子节会把那些表收进去）。正文如下，照写：

````markdown
## 吃腻与吃顺口

吃腻了、吃顺口了和饿、困一样是身体感觉，由引擎按人物声明 `tastes` 的重样厌倦度 `repeat_fatigue` 与熟店依恋度 `familiar_attachment`（见[配置](08-configuration.md#configuration-人物声明)「人物声明」）算出；对这一份、这家店好不好的评价，以及吃不吃、换不换，仍由人物决定。引擎不拒绝任何一次下单，不因为腻少给热量，也不替人物写看法。

```mermaid
flowchart LR
    Eat["收到一份食品、零食或饮料，或做完一件供餐的事"] --> Own["先结算这一份原有的效果"]
    Own --> Read["把这一份涉及的行换算到此刻"]
    Read --> Verdict["按两条线定这一份的胃口结论"]
    Verdict --> Relax["结论定放松需要的一笔"]
    Relax --> Write["把这一份写进口味表"]
```

口味表是人物状态里的一张表，形状见[状态与序列化](09-io-formats.md)「世界、人物与活动」。行分三种：吃过的每件商品（含做饭用过的食材包）、做完过的每件没用食材包的供餐的事（按这条地点内容认）、卖出过食品零食饮料给本人的每家实际卖出商铺。每行存厌倦存量 `fatigue_stock`（公式里记作 s0）、习惯存量 `habit_stock`（h0）与上次进食时刻 `last_eaten_at`（t0）。一样东西在口味表里没有行，就是尚未尝过；行只增不删，两个档位都是 `none` 的人吃过的东西也建行。

只在两种时刻写口味表：

- 真实收货结算的那一刻。到店拿到、外卖送到、快递取件、即时电子履约走同一个收货入口；类别是食品、零食、饮料的商品一份写一次，同款两份写两次；到店与外卖另写这一份的实际卖出商铺那一行，快递取件与即时电子履约没有商铺行。商品类（含食材包）的收货不写。
- 地点内容做完、这条内容的完成效果写了 `food` 的那一秒（供餐的事）。这项活动存着的所用的食材包是收到的商品时写那件商品的行，没有存、或存的是家里原有的食材时写这条内容的行；不写商铺行。什么时候算做完、存着的是哪份食材包见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」。

读取都按离上次进食过了多久换算出此刻的存量，时刻都是纪元整数秒。环境层的清单与搜索、个人助手完结时的行只换算、不写回；结算一份时也先换算，写回的只有这一份写进去之后的那一行：

| 量 | 公式 |
| --- | --- |
| 此刻的厌倦存量 | `s(t) = s0 × 2 ^ (−(t − t0) ÷ τs)` |
| 此刻的习惯存量 | `h(t) = h0 × 2 ^ (−(t − t0) ÷ τh)` |

一份在 `t` 写进一行：先按上式换算（没有行时两个存量都按 0），再加上这一份，并把上次进食时刻改成 `t`：

| 写入 | 公式 |
| --- | --- |
| 厌倦存量 | `s0 ← s(t) + c × φ` |
| 习惯存量 | `h0 ← max(0, h(t) + c × α × w(q))` |
| 上次进食时刻 | `t0 ← t` |

两条线：厌倦存量不小于腻线就是腻；不腻、而且习惯存量不小于顺口线就是顺口。

| 量 | 取值 |
| --- | --- |
| 厌倦存量半衰期 `τs` | 36 小时（129600 秒） |
| 习惯存量半衰期 `τh` | 21 天（1814400 秒） |
| 每份加的厌倦量 `φ`，按重样厌倦度 | `none` 0，`low` 0.75，`medium` 1.4，`high` 2.2 |
| 每份加的习惯量 `α`，按熟店依恋度 | `none` 0，`low` 0.15，`medium` 0.3，`high` 0.6 |
| 品质权重 `w(q)` | 好 +1，中 +0.5，坏 −2；快递取件、即时电子履约与供餐的事没有品质，按中计 |
| 系数 `c` | 商品行与供餐的事那一行 1，商铺行 0.5 |
| 腻线、顺口线 | 都是 1 |
| 吃腻的那一份 | 放松需要加 0.06，到 1 为止 |
| 吃顺口的那一份 | 放松需要减 0.05，到 0 为止 |

每一档对人物写成哪一句话见[人物](06-agent.md)「人物身份与画像」。

这一份的胃口结论按吃下这一份之前、换算到此刻的存量依次判断，取第一个成立的：

| 次序 | 条件 | 胃口结论 |
| :---: | --- | --- |
| 1 | 这样东西（这件商品或这件供餐的事）的行腻 | `fatigued` |
| 2 | 这一份有实际卖出商铺，且这家店的行腻 | `store_fatigued` |
| 3 | 这样东西的行顺口，且这一份的品质不是坏 | `familiar` |
| 4 | 其余，包括这样东西还没有行 | 没有结论 |

结论定放松需要的一笔：`fatigued` 与 `store_fatigued` 加，`familiar` 减，数额见上表；没有结论就没有这一笔。实得是到 1 或到 0 为止后真正改变的量，可以为 0。同一份的结算次序固定：先结算这一份原有的效果（食品与零食的热量、饮料的放松需要缓解、供餐的事的三项完成效果；到店与外卖的品质在这之后、定结论之前抽好），再定结论、结算这一笔，最后把这一份写进口味表；同一秒的第二份按第一份写进去之后的存量判断。结论、这一笔的应得与实得记在这一份的收货事件或活动进度事件上，见[记录引擎](05-recording-engine.md)「事件与来源」；结论写成的半句见[人物](06-agent.md)「进度、待办与记忆」。这一笔不新增唤醒原因：放松需要因此跨档时按体感变化照常判定，人物睡着时不叫醒。

同一条记录重复收货、提前结束或运行截止时没做完的事，都不写口味表、不结算这一笔。口味表随世界进检查点；读取不写状态，所以从检查点恢复、重放与不中断的运行逐值相同，与人物被观察了几次无关。
````

### 模拟引擎 `docs/design/04-simulation-engine.md`

#### 「世界与请求」

```markdown
现句（第 5 行）：（由 `personas/*.toml` 声明）、一个全局离散时钟和一份唯一已提交世界 `WorldState`（结构版本 `WORLD_SCHEMA_VERSION = 19`）。

改为：（由 `personas/*.toml` 声明）、一个全局离散时钟和一份唯一已提交世界 `WorldState`（结构版本 `WORLD_SCHEMA_VERSION = 20`）。
```

#### 「出行、内容与搜索」：所用的食材包

第 356–360 行（食品状态、食材包状态的定义与「开始时用掉食材包状态的活动都写所用的食材包」）不改。推导那一段整段替换：

```markdown
现句（第 362–368 行）：所用的食材包只从本人已提交的回调效果推出，不另外存储。收货的 `reset_to_cap` 记下这个状态最近一次重置的商品与收到时刻，后收到的顶掉先收到的，所以 cap 为 1 时先后收到两份，用的是后一份。开始时的 `consume_on_start` 以它唯一的起因，即这次开始调用的受理结果，找到用掉状态的活动；这项活动所用的食材包是这条 `consume_on_start` 之前同一状态最近一条 `reset_to_cap` 的商品与收到日期，此前这个状态从未被商品重置过（运行开始时 `initial` 已不小于 1）时是家里原有的食材。受理结果与 `consume_on_start` 同一次提交写入，同一批读到的受理结果里找不到起因是运行故障 `Grocery kit use has no start result`。推导是事件的纯函数：分批读与一次读完结果相同，恢复、重新打开存储和分支以后从事件重算，结果逐值相同。

改为：所用的食材包存在人物与活动的状态里，形状见[状态与序列化](09-io-formats.md)「世界、人物与活动」。真实收货按 `reset_on_goods` 把一个食材包状态置为上限（`reset_to_cap`，状态原已在上限也算）时，同一刻在人物的 `kit_resets` 里、这个状态名下记下这件商品与收货时刻，后收到的顶掉先收到的，所以 cap 为 1 时先后收到两份，用的是后一份；`gain_on_goods` 的累加与不是食材包状态的重置都不记。开始一件凭食材包状态的地点内容时，在把状态减 1 的同一刻，把人物此刻这个状态名下的记录另建一份抄进这项活动的 `kit`；这个状态从未被商品重置过（运行开始时 `initial` 已不小于 1）时，抄进去的是商品与时刻都为空的记录，即家里原有的食材。减 1 排在驿站取件之后，所以同一次受理在驿站领到的食材包就是这次用的。抄进去以后，这项活动的 `kit` 在暂停、恢复、系列接下一集、结束与截断时都不变，之后再收到的食材包只改人物的记录。所用的食材包只有这一个出处：下面三种写法、口味表、日月年回顾的次数统计、零点计划输入与个人助手的上下文都读活动里的 `kit`，不从事件推导；两份记录随世界进检查点，恢复、重新打开存储和分支后逐值相同。
```

```markdown
现句（第 537–538 行）：`details.content` 与 `details.contents` 每行的键集不变，`summary` 是目录摘要原文；这项活动开始时用掉了食材包状态、而这一行的内容凭的正是那个状态时，摘要后接结果式食材包句，见上文。

改为：`details.content` 与 `details.contents` 每行的键集不变，`summary` 是目录摘要原文；这项活动的 `kit` 不为空时，每一行的摘要后接结果式食材包句，见上文。受理当刻沙盒回传的开始结果与收尾结果用同一个投影，同样带这句。
```

第 370–379 行的三种写法表与「食材包句只写商品名与收到日期，不写状态名」一句不改。

#### 「出行、内容与搜索」：做完供餐的事

```markdown
现句（第 524 行句末）：同一件事再做一遍再算一次，不设每天次数限制。

改为：同一件事再做一遍再算一次，不设每天次数限制。做完的这一集写了 `food`（供一餐或一份零食，即供餐的事）时，同一秒在三个成员之后再结算一份口味：系列取刚做完的那一集，`kit` 怎样存下见上文；条件与上面的完成效果相同（做完才算，提前结束和运行截止时没做完不算，再做一遍再算一次，从检查点恢复不重复）。记在哪一行、商铺行与品质、胃口结论、放松需要的一笔与口味表的写法见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」，证据见[记录引擎](05-recording-engine.md)「事件与来源」。
```

第 525 行「完成效果不是唤醒原因，不发通知」不改：这一笔使放松需要跨档时走现有的体感变化规则。

#### 「搜索（`search_world` 与 `LLM Search Session`）」

流程图节点：

```markdown
现句（第 560 行）：    Eval --> Fact["complete_searches 执行 Fact Guard 投影与 app_use 归属，置 concluded_at 释放副槽位"]

改为：    Eval --> Fact["complete_searches 执行 Fact Guard 投影、写胃口结论与 app_use 归属，置 concluded_at 释放副槽位"]
```

在第 577 行那一段（以「子会话使用纯内存确定性只读工具集」开头）之后、「随后 `LifeEngine.complete_searches(outcomes)` 在单次主线程事务内完成确定性结算：」之前，新起一段：

```markdown
`search_goods` 的商品候选次序：此刻可下单的排在前面，同一组之内按这次搜索的确定性打散。每件候选商品按随机键 `search-order:{action_id}:{goods_id}` 抽一个数（键与取法见[配置](08-configuration.md#configuration-随机键)），按它升序，相同时按 `goods_id` 升序。次序不看单价、商铺评分、人设、记忆、口味表和余额，子会话的隔离不变。同一次搜索里翻页、换筛选条件时，同一件商品的相对先后不变；换一次搜索，次序就换；恢复和重放得到同一次序。人物想要便宜的，就在搜索意图里写预算，子会话用 `search_goods` 现有的单价上限 `max_price_yuan` 筛选。`search_places` 仍按最短路距离排。人物经 `lookup_targets` 按名称检索的商品目标只列名称、不带价格，次序照旧。下单后的选店规则不变，见「购买、付款与收货」。
```

本节末尾一句：

```markdown
现句（第 596 行）：两个随机键见[配置](08-configuration.md#configuration-随机键)；代谢当量见[交换引擎](02-exchange-engine.md)「身体共同结算」。

改为：三个随机键（搜索时长、搜索默认下单 app 归属、搜索候选次序）见[配置](08-configuration.md#configuration-随机键)；代谢当量见[交换引擎](02-exchange-engine.md)「身体共同结算」。
```

`complete_searches` 的三条结算之中，在「**`Fact Guard` 事实投影**」那一条之后新增一条：

```markdown
- **胃口结论**：生成 `goods_rows` 之后，按搜索结束那一秒对本人口味表只读换算（[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」），给每一行写机器键 `palate`。只对食品商品判断（类别是 `meal`、`snack`、`drink` 的商品与食材包，定义见[人物](06-agent.md#agent-记忆的类别)「记忆的类别」），其余行为 null；对食品商品依次取第一个成立的：这件商品的行腻为 `fatigued`；这一行有实际卖出商铺 `store_id` 且这家店的行腻为 `store_fatigued`；这件商品的行顺口为 `familiar`；口味表里没有这件商品的行为 `untried`；都不成立为 null。只读，不写口味表，也不改别的结算。子会话的 `search_goods` 与 `inspect_goods_offers` 回执用的是同一个报价行构造，不带 `palate`；结论只在完结结算交还人物时附加，交给人物的短语写法见[人物](06-agent.md)「进度、待办与记忆」。
```

#### 「个人助手（`ask_assistant` 与 `AssistantSessionRunner`）」

「**在途目的地城市锚定**」这条的末尾，即「……并在 `inspect_goods_offers` 在途响应中附带 `buyable_in_transit: bool`。」之后补一句：

```markdown
个人助手的 `search_goods` 用与「搜索」相同的商品候选次序，随机键里的 `action_id` 是开始这次 `ask_assistant` 咨询的那条动作；同一次咨询里各次查询的次序一致。
```

商品卡片：

```markdown
现句（第 646 行）：调用 `project_goods_row` 与 `project_place_row` 生成权威 `goods_rows` 与 `place_rows`，写入 `activity.data["answer"] = {"reply": outcome.reply, "goods_rows": goods_rows, "place_rows": place_rows}`。

改为：调用 `project_goods_row` 与 `project_place_row` 生成权威 `goods_rows` 与 `place_rows`，商品卡片按「搜索」的胃口结论规则另写 `palate`（按完成那一秒换算，地点卡片不写），写入 `activity.data["answer"] = {"reply": outcome.reply, "goods_rows": goods_rows, "place_rows": place_rows}`。
```

#### 「购买、付款与收货」

```markdown
现句（第 772 行）：真实付款生成信封资金变化；真实收货应用[交换效果](02-exchange-engine.md)、回调状态重置（`reset_to_cap`）与收货累加（`gain_on_receipt`）和个人事务累计。

改为：真实付款生成信封资金变化；真实收货应用[交换效果](02-exchange-engine.md)、回调状态重置（`reset_to_cap`）与收货累加（`gain_on_receipt`）和个人事务累计。一份收货依次结算：这一份原有的效果；品质（只到店与外卖）；口味（只食品、零食与饮料：胃口结论、放松需要的一笔、写口味表，到店与外卖写商品行与实际卖出商铺行，快递取件与即时电子履约只写商品行，规则见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」）；收货事件；回调状态重置与收货累加，重置的是食材包状态时同一刻记下人物的 `kit_resets`（见「出行、内容与搜索」）。
```

```markdown
现句（第 774 行）：同款多份分别结算，重复处理已收货的记录直接返回原状态。

改为：同款多份分别结算，后一份按前一份写进口味表之后的存量判断；重复处理已收货的记录直接返回原状态，不再写口味表，也不再结算放松需要的那一笔。
```

```markdown
现句（第 775 行）：在地点做完写了完成效果的事只结算完成效果，不是收货，不重置回调状态，不累计个人事务。

改为：在地点做完写了完成效果的事只结算完成效果（写了 `food` 的另结算一份口味，见「出行、内容与搜索」），不是收货，不重置回调状态，不累计个人事务。
```

#### 「回调事务」

```markdown
现句（第 855 行句末）：，起因均为 `goods_received` 事件。

改为：，起因均为 `goods_received` 事件。重置的是食材包状态时，同一刻在人物的 `kit_resets` 里记下这件商品与收货时刻，见「出行、内容与搜索」。
```

#### 「原子性与恢复」

```markdown
现句（第 872 行）：`环境层` 逐键比对 `observed_at`、`body`（仅含发生分级变化的体感子键）、`location`、`weather`、`duty`、`tomorrow`；

改为：`环境层` 逐键比对 `observed_at`、`body`（仅含发生分级变化的体感子键）、`palate`（变了整份输出）、`location`、`weather`、`duty`、`tomorrow`；
```

「唤醒、日计划与个人事务」的唤醒表不改：胃口不是唤醒原因，放松需要跨档沿用 `felt_band_change`。

### 记录引擎 `docs/design/05-recording-engine.md`

#### 「事件与来源」：身体结算与收货

第 90 行一段里改三句。

```markdown
现句（第 90 行）：不适脉冲对着共同结算之后的身体计算，世界里加的是分录登记的同一个数额。

改为：不适脉冲对着共同结算之后的身体计算，数额取三者中最小的一个：超出两小时的计费小时数乘[交换引擎](02-exchange-engine.md)「放松与社交需要」的每小时增量、1 减「结算后」的放松需要、1 减此刻世界里这位人物的放松需要（同一秒先结算的吃腻那一笔可能已使世界里的值高于「结算后」）；世界里加的是分录登记的同一个数额。
```

```markdown
现句（第 90 行）：同一秒的收货（到店购买完成、即时电子收货、外卖送达、驿站取件）和地点内容的完成效果不进这条记录，只记在各自的事件上。

改为：同一秒的收货（到店购买完成、即时电子收货、外卖送达、驿站取件）、地点内容的完成效果，以及随它们结算的胃口那一笔都不进这条记录，只记在各自的事件上。
```

```markdown
现句（第 90 行）：`goods_received` 的 `applied` 等于该事件登记的分录数额之和，不用前后两个数相减；没有分录时是 `0.0`。

改为：`goods_received` 的 `applied` 等于这一份原有效果（食品与零食的补能、饮料与商品的缓解）登记的分录数额之和，不含胃口那一笔，不用前后两个数相减；没有这类分录时是 `0.0`。
```

第 90 行这一段之后新起一段，照写：

```markdown
收到食品、零食或饮料时，`goods_received` 的 `data` 在原有字段上恒带胃口结论 `palate`，四种履约都带；商品类的收货不带这个键。值为 null（这一份没有胃口结论，没有那一笔），或恰为 `{verdict, provided, applied}`：`verdict` 是 `fatigued`（这件东西腻了）、`store_fatigued`（卖它的这家店腻了，只在到店与外卖上出现）、`familiar`（吃顺口了）之一；`provided` 是这一笔的定额，`applied` 是到 1 或到 0 为止后实际改变的量，可以为 0；方向由结论定，判定与数额见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」，本文不复写数值。`applied` 不为 0 时写一条分录：资源 `relaxation_need`，`owner` 为 `agent:{agent_id}`，`fatigued` 与 `store_fatigued` 是 `source`、`familiar` 是 `drain`，数额等于 `applied`，`cause` 为 `palate:verdict`，排在这一份原有效果的分录之后；为 0 时不写分录。结论与分录只在结算那一刻写一次；重复处理已收货的记录不再写。这一笔从不写在 `action_result` 上，所以不会被当作业务拒绝的放松脉冲。
```

#### 「事件与来源」：完成效果证据

```markdown
现句（第 94 行）：做完了一条写了 `completion_effects` 的地点内容时，它是恰含 `food`、`relaxation_relief`、`social_relief` 三个键的对象，没有声明的成员为 null。

改为：做完了一条写了 `completion_effects` 的地点内容时，它是恰含 `food`、`relaxation_relief`、`social_relief`、`palate` 四个键的对象，没有声明的成员为 null，`food` 为 null 时 `palate` 也为 null。
```

成员表在 `relaxation_relief`、`social_relief` 一行之后加一行：

```markdown
现句（第 99 行）：| `relaxation_relief`、`social_relief` | `{tier, provided, applied}`：`provided` 是档位的量；`applied` 是实际减少的量，需要已为 0 时为 0 |

改为：| `relaxation_relief`、`social_relief` | `{tier, provided, applied}`：`provided` 是档位的量；`applied` 是实际减少的量，需要已为 0 时为 0 |
| `palate` | 与 `goods_received` 的 `palate` 同形：null，或 `{verdict, provided, applied}`；供餐的事没有商铺，`verdict` 只取 `fatigued` 或 `familiar` |
```

```markdown
现句（第 101 行）：每个实得不为 0 的成员一条分录，按 `food`、`relaxation_relief`、`social_relief` 的次序排在这条事件 `resource_flows` 的最前：

改为：每个实得不为 0 的成员一条分录，按 `food`、`relaxation_relief`、`social_relief`、`palate` 的次序排在这条事件 `resource_flows` 的最前：
```

```markdown
现句（第 102 行）：`food` 是 `energy_kcal` 的 `source`，`cause` 为 `settle:shared:energy_kcal`；两项缓解是 `relaxation_need`、`social_need` 的 `drain`，`cause` 为 `content:completion`。

改为：`food` 是 `energy_kcal` 的 `source`，`cause` 为 `settle:shared:energy_kcal`；两项缓解是 `relaxation_need`、`social_need` 的 `drain`，`cause` 为 `content:completion`；`palate` 是 `relaxation_need` 的 `source`（`fatigued`）或 `drain`（`familiar`），`cause` 为 `palate:verdict`。
```

```markdown
现句（第 104 行）：值为 null 或对象；为对象时键恰为三个成员、`data.content.completed` 为真、`data.content.app_id` 为 null；每个非空成员的键恰如上表、`tier` 在该成员的档位表内。

改为：值为 null 或对象；为对象时键恰为四个成员、`data.content.completed` 为真、`data.content.app_id` 为 null；`food`、`relaxation_relief`、`social_relief` 中每个非空成员的键恰如上表、`tier` 在该成员的档位表内；`food` 为 null 时 `palate` 为 null；`palate` 不为 null 时键恰为 `verdict`、`provided`、`applied`，`verdict` 是 `fatigued` 或 `familiar`，两个数是有限数（不收布尔），`provided` 为正，`applied` 不小于 0、不大于 `provided`。
```

#### 「数字足迹」

第 244 行一段里改两句。

```markdown
现句（第 244 行）：即时电子收货（`instant`）与快递取件（`station_pickup`）只写订单基础收货字段，既不写 `store_id` 也不写 `quality`。

改为：即时电子收货（`instant`）与快递取件（`station_pickup`）既不写 `store_id` 也不写 `quality`；食品、零食与饮料的这两种收货照样带胃口结论 `palate`（见「事件与来源」）。
```

```markdown
现句（第 244 行）：核验按 `order_id` 对应已履约订单，检查商铺一致、品质合法、来源事件一致，每份只有一条收货。

改为：核验按 `order_id` 对应已履约订单，检查商铺一致、品质合法、来源事件一致，每份只有一条收货。食品、零食与饮料的收货另带胃口结论 `palate`（见「事件与来源」），`receipt` 收货行沿用来源事件的 `palate`，`received` 经历行不带。核验另查：`palate` 恰出现在这三类的收货事件与收货行上、行与事件的值相等、形状合法、`store_fatigued` 只出现在到店与外卖上；不按分录重算、不复核定额。任一条不成立先写英文错误日志，再报 `Goods receipt palate disagrees with its order or source`。
```

#### 「冻结输入、检查点与分支」

```markdown
现句（第 623 行）：`AgentState.day_session` 日会话状态，`WORLD_SCHEMA_VERSION = 19`）和全体人物工作区素材。

改为：`AgentState.day_session` 日会话状态，`WORLD_SCHEMA_VERSION = 20`）和全体人物工作区素材。
```

#### 「完整导出认证」

```markdown
现句（第 658 行）：导出清单的结构号 `EXPORT_SCHEMA_VERSION` 是 11（`activities.jsonl` 新增 `assistant` 活动终态快照，`app-usage.jsonl` 纳入个人助手前台执行区间）。

改为：导出清单的结构号 `EXPORT_SCHEMA_VERSION` 是 12（`purchases.jsonl` 的食品、零食与饮料收货行带胃口结论 `palate`；`activities.jsonl` 的活动带所用的食材包 `kit`，搜索与个人助手答案的商品行带胃口结论 `palate`）。
```

质量报告结构号 13 与运行清单 v10 不变：两者的键集与取值域都没有变。

#### 「运行比对」

```markdown
现句（第 761 行）：支持 `WORLD_SCHEMA_VERSION = 19`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`EXPORT_SCHEMA_VERSION = 11` 与 `quality.json` v13

改为：支持 `WORLD_SCHEMA_VERSION = 20`、`RUN_MANIFEST_SCHEMA_VERSION = 10`、`EXPORT_SCHEMA_VERSION = 12` 与 `quality.json` v13
```

```markdown
现句（第 787 行）：`RUN_MANIFEST_SCHEMA_VERSION = 10`、`WORLD_SCHEMA_VERSION = 19`、`extra_body.prompt_cache_key`

改为：`RUN_MANIFEST_SCHEMA_VERSION = 10`、`WORLD_SCHEMA_VERSION = 20`、`extra_body.prompt_cache_key`
```

### 人物 `docs/design/06-agent.md`

#### 「人物身份与画像」

```markdown
现句（第 5 行）：（`PersonaConfig` v3，按文件名升序读取，全局 `agent_id` 与去空白后 `name` 唯一）

改为：（`PersonaConfig` v4，按文件名升序读取，全局 `agent_id` 与去空白后 `name` 唯一）
```

```markdown
现句（第 15 行）：    Table --> Body["身体：饭点、困意、欠觉、社交需要增长"]

改为：    Table --> Body["身体：饭点、困意、欠觉、社交需要增长"]
    Table --> Taste["口味表：每份加的厌倦量与习惯量"]
```

```markdown
现句（第 19 行）：卡片逐字段照搬对应 `personas/*.toml`，不调用模型：身份、关系、当前处境、习惯、口味与应对方式原样进入；

改为：卡片逐字段照搬对应 `personas/*.toml`，不调用模型：身份、关系、当前处境、习惯、口味与应对方式原样进入，口味的两个档位 `repeat_fatigue`、`familiar_attachment` 照填的档位名进卡片，人设层与卡片文本再把它们各写成下文两个口味档位表里那一档的一句话；
```

「用途 | 读什么」表在「身体：饭点加成、困意、欠觉、社交需要增长」一行之后加一行：

```markdown
现句（第 31 行）：| 身体：饭点加成、困意、欠觉、社交需要增长 | 对应 `personas/*.toml` |

改为：| 身体：饭点加成、困意、欠觉、社交需要增长 | 对应 `personas/*.toml` |
| 口味表：每份加的厌倦量与习惯量 | 对应 `personas/*.toml` 的 `tastes.repeat_fatigue` 与 `tastes.familiar_attachment`，结算时直接读，不存进世界 |
```

在本节末尾（「零点计划保持 `HH:MM–HH:MM`，分钟的取整规则相同，三处显示同一分钟；身体和评估用原值。」之后）新增一段与一张表，照写：

```markdown
两个口味档位各写成一句固定的话，人物从第一天起就知道自己是哪类人；档位名与任何数值都不出现。人设层 `tastes` 的 `repeat_fatigue`、`familiar_attachment` 两键是下表所填那一档的格子；卡片文本在口味那一行之后另起一行「同一样东西：〈重样厌倦度那一格〉。〈熟店依恋度那一格〉。」，所以人设层用的字段仍都在卡片文本里。这一行至多 67 个汉字（两档都是 `low` 时），计入卡片文本的 600 汉字。格子对应的数值见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」。

| 档位 | 重样厌倦度 `repeat_fatigue` | 熟店依恋度 `familiar_attachment` |
| :---: | --- | --- |
| `none` | 天天吃也不腻 | 吃多少回都不算常吃的 |
| `low` | 连吃两天，只在吃完当晚不想再吃同款；连吃四天，第五天中午还腻，歇一天就好 | 一两天吃一回、每回品质都好，吃上八九回才算常吃；一周只吃一回养不成 |
| `medium` | 吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好 | 每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月 |
| `high` | 吃一顿，第二天还腻；连吃两天，后面两天都腻 | 品质好的吃上两回就认准；连吃十天后停下，大约还记五十天 |

例如两档都是 `medium` 时，卡片文本这一行是「同一样东西：吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好。每回品质都好，吃上四回算常吃；连吃十天后停下，大约还记一个月。」。
```

#### 「提示与工具」

```markdown
现句（第 71 行）：| 主循环系统层（`life_system_layer`） | 返回原有 `22` 条规则 | 追加个人助手规则 `ASSISTANT_SYSTEM_RULE`（共 `23` 条） |

改为：| 主循环系统层（`life_system_layer`） | 返回原有 `23` 条规则 | 追加个人助手规则 `ASSISTANT_SYSTEM_RULE`（共 `24` 条） |
```

系统层话题段末尾补新的一条规则所讲的话题（逐字原文只在代码里）：

```markdown
现句（第 100 行）：跨越零点时重置为新日会话。规则文字只在系统层写一次，逐字原文只在代码里；工具说明只写用途与参数格式。

改为：跨越零点时重置为新日会话；原有规则之后、个人助手规则之前新加的一条讲胃口：环境层的 `palate` 列最近吃腻的和常吃顺口的，可以是商品、店或在地点做完能解饿的那件事，喝的也算，两张都可以为空；搜索结果行与个人助手的商品卡片上可能带一个胃口短语，收货那一条和做完一顿饭那一行末尾可能接半句；这些和饿、困一样是身体感觉，按人设层 `tastes` 的两句话和最近吃过的东西给出，吃不吃、换不换、怎么评价这家店仍由人物自己定。规则文字只在系统层写一次，逐字原文只在代码里；工具说明只写用途与参数格式。
```

```markdown
现句（第 113 行）：人设层只由人物卡片构建，键依次是 `layer`、`identity`、`rhythm`、`habits`、`tastes`、`coping`、`relationships`；

改为：人设层只由人物卡片构建，键依次是 `layer`、`identity`、`rhythm`、`habits`、`tastes`、`coping`、`relationships`；`tastes` 的键依次是 `content_genres`、`food_preferences`、`media`、`repeat_fatigue`、`familiar_attachment`，后两键是「人物身份与画像」两个口味档位表里所填那一档的话；
```

```markdown
现句（第 164–166 行）：完成效果的两项缓解和完成效果的证据不进任何提示层，完成效果体现在饥饿、放松与社交体感上。凭食材包状态（`reset_on_goods` 非空的食品状态）的内容，在开始结果与终结结果的内容摘要、今天条目的核验行和零点计划输入的结束句里写出所用食材包和收到日期，运行开始以来还没收到过时写家里原有的食材；

改为：完成效果的两项缓解和完成效果的证据不进任何提示层，完成效果体现在饥饿、放松与社交体感上；做完供餐的事时定下的胃口结论只以〈胃口段〉的半句写进今天条目的结束行，吃过的这一顿经口味表进环境层的 `palate`（见「今天条目」「环境层」）。凭食材包状态（`reset_on_goods` 非空的食品状态）的内容，在开始结果与终结结果的内容摘要、今天条目的核验行和零点计划输入的结束句里写出这项活动存下的所用的食材包和收到日期，这个状态从没被商品重置过时写家里原有的食材；
```

```markdown
现句（第 204 行）：  - `环境层`：逐键比对 `("observed_at", "body", "location", "weather", "duty", "tomorrow")`，`body` 仅含发生分级变化的体感子键（`appetite`、`sleepiness`、`relaxation`、`social`）；

改为：  - `环境层`：逐键比对 `("observed_at", "body", "palate", "location", "weather", "duty", "tomorrow")`，`body` 仅含发生分级变化的体感子键（`appetite`、`sleepiness`、`relaxation`、`social`），`palate` 变了整份输出；
```

#### 「环境层」

```markdown
现句（第 214 行）：环境层的身体感觉使用[交换引擎](02-exchange-engine.md)的饥饿、困倦、放松需要与社交需要四项体感。

改为：环境层的键依次是 `layer`、`observed_at`、`body`、`palate`、`location`、`weather`、`duty`、`tomorrow`。环境层的身体感觉使用[交换引擎](02-exchange-engine.md)的饥饿、困倦、放松需要与社交需要四项体感。
```

其后新起一段，照写：

```markdown
胃口写在 `palate` 里，排在 `body` 之后，总是出现，不看饿不饿。它是闭合对象，键依次是 `fatigued`（最近吃腻的）与 `familiar`（常吃顺口的），各是至多 3 个名称的数组，可以为空。两张清单来自观察时刻对本人口味表的只读换算（[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」）：`fatigued` 列腻的行，按厌倦存量从大到小；`familiar` 只列不腻而顺口的行，按习惯存量从大到小；存量相同时按名称的码点序，再按行的种类（商品、内容、商铺）与身份。商品、供餐的事与商铺都可以上榜：商品行写商品名（含食材包），供餐的事那一行写这条内容的标题，商铺行写地点显示名（分店带全角括号）；不同的行同名时照列。观察只换算、不写口味表，所以看多少次结果都一样。胃口不是四项体感之一：它不进 `felt_bands_at_last_decision`，清单变了不叫醒人物，只随下一次观察或差量带给他；个人助手的即时环境不带它。人物只看到名称，存量、半衰期与档位都不出现。
```

第 236 行「`tomorrow` 总是出现，排在 `duty` 之后，是环境层的最后一个键」不改。

#### 「进度、待办与记忆」

```markdown
现句（第 303 行）：| `goods_rows` | 经 `Fact Guard` 二次白名单核验并按搜索结束时刻实时世界状态生成的商品报价行（至多 20 项） |

改为：| `goods_rows` | 经 `Fact Guard` 二次白名单核验并按搜索结束时刻实时世界状态生成的商品报价行（至多 20 项），有胃口短语的行多一个 `palate` 键 |
```

`goods_rows` 字段表在 `product` 一行之后加一行：

```markdown
现句（第 312 行）：| `product` | 商品的完整名称，可以照抄进购买的 `target` |

改为：| `product` | 商品的完整名称，可以照抄进购买的 `target` |
| `palate` | 胃口短语，按机器行的胃口结论写：`fatigued`「刚吃过有点腻」，`store_fatigued`「这家店最近吃得多」，`familiar`「常吃顺口」，`untried`「尚未尝过」；这一行是饮料时把「吃」换成「喝」（「刚喝过有点腻」「这家店最近喝得多」「常喝顺口」，「尚未尝过」不变）；结论为 null 时不写这个键，所以只有食品、零食、饮料与食材包的行可能有它。结论怎样定见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」；个人助手的商品卡片是同一个字段 |
```

```markdown
现句（第 613 行）：人物搜索商品或下单时，可依据商铺评分、口味和价格形成期待。收货后的进度、今天条目的「核验」、步尾已核验经历与日回顾沿用同一份收货事实。

改为：人物搜索商品或下单时，可依据商铺评分、行上的胃口短语、口味和价格形成期待。收货后的进度、今天条目的「核验」、步尾已核验经历与日回顾沿用同一份收货事实；胃口半句只写在进度层的收货记录与今天条目的收货品质行里（日回顾的输入因此带它），已核验经历与零点计划输入里的收货句不带。
```

#### 「进度层的下界与带入的记录」

```markdown
现句（第 372 行）：到店拿到和外卖送到时，每份商品产生一条 `receipt`，带发生时刻、商铺名称 `store`、商品名称 `product` 和这一份的 `quality`。

改为：到店拿到和外卖送到时，每份商品产生一条 `receipt`，带发生时刻、商铺名称 `store`、商品名称 `product` 和这一份的 `quality`；这一份有胃口结论时另带 `palate`，值是「今天条目」〈胃口段〉去掉开头「，」的半句，没有结论时不写这个键。
```

第 367 行「`result` 与 `AgentSandbox` 回传动作结果使用的是同一个公开投影（凭食材包状态的开始结果与完成结果带食材包句）」不改：所用的食材包读活动里的 `kit` 之后，沙盒回传的结果同样带这句，正文从此与实现一致。

#### 「今天条目」

```markdown
现句（第 500 行）：| 结束行 | 〈标注〉+ 空格 + 〈起〉–〈止〉+〈暂停段〉+〈终局段〉+〈标题段〉+〈食材段〉 |

改为：| 结束行 | 〈标注〉+ 空格 + 〈起〉–〈止〉+〈暂停段〉+〈终局段〉+〈标题段〉+〈食材段〉+〈胃口段〉 |
```

```markdown
现句（第 509 行）：| 收货品质行 | 〈时刻前缀〉+ 实际卖出商铺、商品和这份的品质 | 「掌柜的店 · 信阳山笋炒腊肉：这份品质中」 |

改为：| 收货品质行 | 〈时刻前缀〉+ 实际卖出商铺、商品和这份的品质 +〈胃口段〉 | 「掌柜的店 · 信阳山笋炒腊肉：这份品质中」「程家小吃城 · 牛肉汤（中）微辣+烧饼2个套餐：这份品质好，连着吃有些腻了」 |
| 〈胃口段〉 | 胃口结论为 `fatigued` 写「，连着吃有些腻了」，`store_fatigued` 写「，这家店连着吃有些腻了」，`familiar` 写「，还是吃惯的老味道」，没有结论为空；这一份是饮料时把「吃」换成「喝」 | 「…：这份品质好，还是吃惯的老味道」「…：这份品质中，连着喝有些腻了」 |
```

```markdown
现句（第 533 行）：〈食材段〉只在这项活动开始时用掉食材包状态时出现，写「，」加所用食材包的短式，

改为：〈食材段〉只在这项活动存着所用的食材包（活动的 `kit` 不为空）时出现，写「，」加所用食材包的短式，
```

在第 533–534 行这一段之后新起一段，照写：

```markdown
〈胃口段〉在收货品质行里读这一份 `goods_received` 的 `palate`；在结束行里读这项活动每次做完供餐的事那条 `activity_progress` 完成效果证据里的 `palate`，按做完的先后，相同的半句只写一次，接在〈食材段〉之后，例如「做饭 18:00–19:00，用1月5日收到的红烧肉食材包，连着吃有些腻了」。条目的短句、完整行与去标题行都带它；跨过零点结束的活动，半句跟着结束行记在结束那天。半句只读事件上的结论，不读口味表此刻的存量，所以条目一经落盘不再改变。快递取件与即时电子履约的收货没有收货品质行，它们的胃口结论只记在事件上，吃过的这一份照样进口味表、经环境层的清单让人物感到。
```

```markdown
现句（第 602 行）：各活动的快照与食材包推导，只是加速，去掉缓存全量重算的结果逐字节相同。

改为：各活动的快照与做完供餐的事的胃口结论，只是加速，去掉缓存全量重算的结果逐字节相同。
```

#### 「记忆的类别」

```markdown
现句（第 697 行）：| 活动结束句：按计划结束、其他终局、起止跨日、暂停区间、出行到达、系列与 app 标题、做饭用的食材包 | 那项活动的类别 |

改为：| 活动结束句：按计划结束、其他终局、起止跨日、暂停区间、出行到达、系列与 app 标题、做饭用的食材包、做完供餐的事的胃口半句 | 那项活动的类别 |
```

#### 「日、月、年回顾」

```markdown
现句（第 785 行）：饮食类是收到的 `meal`、`snack`、`drink` 商品各计一次，以及结束了的、用了食材包的活动所用的食材包各计一次（食材包按做饭计，收货不另计）；

改为：饮食类是收到的 `meal`、`snack`、`drink` 商品各计一次，以及结束了的活动里存着的所用的食材包是收到的商品时，按那件商品各计一次（食材包按做饭计，收货不另计）；
```

日回顾请求段补一句话题（逐字模板只在代码里）：

```markdown
现句（第 793–794 行）：感受和看法以自述为准，不替人物编没写过的感受，字数紧时先省经过的细节、留下感受和看法，也不拿别的日子作比较。

改为：感受和看法以自述为准，不替人物编没写过的感受；核验里收货那一行或做完一顿饭那一行末尾写着腻了、吃（喝）惯了的半句，是人物当时的身体感觉，照实写进日记，这不算拿别的日子作比较；字数紧时先省经过的细节、留下感受和看法，也不拿别的日子作比较。
```

#### 「LLM Search Session 与 `Fact Guard`」

```markdown
现句（第 1003 行）：数字人 `personas/*.toml` 人设、个人记忆、`MEMORY.md` 与资金余额绝不进入搜索子会话 |

改为：数字人 `personas/*.toml` 人设、个人记忆、`MEMORY.md` 与资金余额绝不进入搜索子会话；口味表与胃口短语同样不进入：`search_goods`、`inspect_goods_offers` 回执里的行不带 `palate`，胃口结论只在 `complete_searches` 交还人物时附加 |
```

#### 「个人助手子会话（`AssistantSessionRunner`）与混合式 `Fact Guard`」

```markdown
现句（第 1037 行）：`body`（四项体感分级文字，严禁数值）与 `balance`（`money_phrase` 可读元字符串） |

改为：`body`（四项体感分级文字，严禁数值）与 `balance`（`money_phrase` 可读元字符串）；不含环境层的胃口 `palate` |
```

```markdown
现句（第 1049 行）：直接单源复用 `state/interaction/search_requests.py`，按 `anchor_location_id` 检索同城或目的地城市门店商品及全图线上商品 |

改为：直接单源复用 `state/interaction/search_requests.py`，按 `anchor_location_id` 检索同城或目的地城市门店商品及全图线上商品；候选次序与搜索相同，回执里的行不带 `palate` |
```

### 配置 `docs/design/08-configuration.md`

#### 「职责与边界」

```markdown
现句（第 22 行）：`personas/*.toml` 的 `schema_version` 为严格整数 `3`，`config.toml` 的 `schema_version` 为严格整数 `5`；

改为：`personas/*.toml` 的 `schema_version` 为严格整数 `4`，`config.toml` 的 `schema_version` 为严格整数 `5`；
```

#### 「人物声明」

```markdown
现句（第 37 行）：| `schema_version` | 必填 | 严格整数 `3` |

改为：| `schema_version` | 必填 | 严格整数 `4` |
```

```markdown
现句（第 54 行）：| `tastes` | 必填 | 表：`content_genres` 至多 6 项，`food_preferences` 至多 6 项，`media` 至多 4 项，每项是非空白文字 |

改为：| `tastes` | 必填 | 表：`content_genres` 至多 6 项，`food_preferences` 至多 6 项，`media` 至多 4 项，每项是非空白文字；`repeat_fatigue`（重样厌倦度）与 `familiar_attachment`（熟店依恋度）必填，各取 `none`、`low`、`medium`、`high` 之一，没有缺省值。每一档对人物写成哪句话见[人物](06-agent.md)「人物身份与画像」，每一档的数值见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」 |
```

```markdown
现句（第 66–67 行）：保留的检查只有表的格式和计算要用的：类型、必填、数值范围（睡眠中点、睡眠需要、社交需要增长是公式的定义域，亲密度是分档的定义域）、提示容量依赖的条数与字数上限和卡片文本的 600 汉字上限，以及时段的那一条。

改为：保留的检查只有表的格式和计算要用的：类型、必填、数值范围（睡眠中点、睡眠需要、社交需要增长是公式的定义域，亲密度是分档的定义域）、两个口味档位的四档取值、提示容量依赖的条数与字数上限和卡片文本的 600 汉字上限，以及时段的那一条。
```

```markdown
现句（第 83 行）：| 其余类型或取值错误 | `<字段>: <英文说明>`；`schema_version = 2` 得到 `schema_version: Input should be 3` |

改为：| 其余类型或取值错误 | `<字段>: <英文说明>`；`schema_version = 3` 得到 `schema_version: Input should be 4`，`tastes.repeat_fatigue = "mid"` 得到 `tastes.repeat_fatigue: Input should be 'none', 'low', 'medium' or 'high'` |
```

缺档位走已有的「缺少必填字段」一行，原因是 `tastes.repeat_fatigue is required` 或 `tastes.familiar_attachment is required`，不另加行。

#### 「唯一种子与随机键」

在「搜索默认下单 app 归属」一行之后加一行，照写：

```markdown
| 搜索候选次序 | `search-order:{action_id}:{goods_id}`。`action_id` 是开始这次 `search_world` 搜索的那条动作，个人助手查商品时是开始这次 `ask_assistant` 咨询的那条动作；`search_goods` 给每件通过筛选的候选商品取这条流的第一个 `random()`，怎样用它排序见[模拟引擎](04-simulation-engine.md)「出行、内容与搜索」 |
```

### 状态与序列化 `docs/design/09-io-formats.md`

#### 「单一状态归属」

```markdown
现句（第 5 行）：运行状态结构版本 `WORLD_SCHEMA_VERSION` 为 `19`，运行清单结构版本 `RUN_MANIFEST_SCHEMA_VERSION` 为 `10`；

改为：运行状态结构版本 `WORLD_SCHEMA_VERSION` 为 `20`，运行清单结构版本 `RUN_MANIFEST_SCHEMA_VERSION` 为 `10`；
```

#### 「世界、人物与活动」

```markdown
现句（第 27 行）：、可选的无栈挂起载荷 `suspended_loop: SuspendedLoopState | None` 以及日会话连续状态 `day_session: DaySessionState | None = None`（初建为 `None`，日内首次唤醒提交后赋值，午夜零点重置与反事实干预时置为 `None`）。

改为：、可选的无栈挂起载荷 `suspended_loop: SuspendedLoopState | None`、日会话连续状态 `day_session: DaySessionState | None = None`（初建为 `None`，日内首次唤醒提交后赋值，午夜零点重置与反事实干预时置为 `None`）、口味表 `taste_table` 以及各食材包状态最近一次被商品重置的记录 `kit_resets`。
```

其后新起一段，照写：

```markdown
口味表 `taste_table` 恰为 `{goods, contents, stores}` 三个对象，分别以商品身份、地点内容身份、实际卖出商铺的地点身份为键；每一行恰为 `{fatigue_stock, habit_stock, last_eaten_at}`：两个存量是有限非负数，`last_eaten_at` 是纪元整数秒。新建世界时三个对象都为空，行只增不删；写入时刻与换算见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」。`kit_resets` 以食材包状态名为键，值恰为 `{goods_id, received_at}`，两项都不为空；从没被商品重置过的状态没有条目，新建世界时为空对象。两个档位不存进世界，结算时读冻结的对应 `personas/*.toml`。所用的食材包记录 `{goods_id, received_at}` 在人物与活动上是同一个形状，抄进活动时另建对象。形状不合的值在写入与加载检查点时由模型拒绝：`KitUse` 两项一空一不空以 `kit goods_id and received_at must both be set or both be null` 拒绝，`kit_resets` 的值没有商品以 `kit_resets entries must name the resetting goods` 拒绝，口味表的存量为负或非有限、时刻为负或带未知字段由 pydantic 拒绝；恢复不另按冻结目录核对口味表、`kit_resets` 与活动 `kit`。
```

```markdown
现句（第 99 行）：出行活动保存所用出行方式的 `travel_method_id`（自带的步行是 `walking`，其余是数据集的身份），其他活动为空；

改为：出行活动保存所用出行方式的 `travel_method_id`（自带的步行是 `walking`，其余是数据集的身份），其他活动为空；开始时用掉食材包状态的地点 `interact` 活动保存所用的食材包 `kit`，恰为 `{goods_id, received_at}`，两项同为 null 表示家里原有的食材，两项同不为 null 表示那件商品与收到时刻，其他活动的 `kit` 为 null；
```

```markdown
现句（第 100 行）：其中 `goods_rows` 保持 `{goods_id, name, category, category_label, price_fen, price_yuan, selling_app_ids, selling_apps, available, reason, fulfillment, total_price_fen, delivery_fee_fen?, selling_app_id, selling_app, store_id, store, rating, expected_at}`

改为：其中 `goods_rows` 保持 `{goods_id, name, category, category_label, price_fen, price_yuan, selling_app_ids, selling_apps, available, reason, fulfillment, total_price_fen, delivery_fee_fen?, selling_app_id, selling_app, store_id, store, rating, expected_at, palate}`（`palate` 是胃口结论 `fatigued`、`store_fatigued`、`familiar`、`untried` 或 null，由完结结算写入；子会话工具回执里的行没有这个键）
```

#### 「输入与模型身份」

```markdown
现句（第 164 行）：清单不保存由人物卡片换算出的数值：社交需要每小时增长在冻结的对应 `personas/*.toml` 里，世界创建时直接读它。

改为：清单不保存由人物卡片换算出的数值：社交需要每小时增长在冻结的对应 `personas/*.toml` 里，世界创建时直接读它；口味的两个档位同样只在冻结的 `personas/*.toml` 里，口味结算时直接读。
```

### 其余设计章节

#### 概述 `docs/design/00-overview.md`「地图中的消费行为」

```markdown
现句（第 58 行）：在做完的那一秒按同一规则补充一份零食或一餐的能量，不经收货，见[交换引擎](02-exchange-engine.md)「收货与费用」。

改为：在做完的那一秒按同一规则补充一份零食或一餐的能量，不经收货，见[交换引擎](02-exchange-engine.md)「收货与费用」。收到食品、零食、饮料和做完这样的事，还按人设的两个口味档位记进口味表：同一样东西或同一家店吃得多会腻，常吃会顺口；人物在环境层、搜索结果行和收货句里读到，吃腻的那一份略增放松需要、吃顺口的略减，见[交换引擎](02-exchange-engine.md)「吃腻与吃顺口」。
```

#### 概述「算法与工程背书总表」

在「能量与体感」一行之后加一行：

```markdown
现句（第 148 行开头）：| 能量与体感 |

改为（新增的下一行）：| 吃腻与吃顺口 | 口味表里吃过的每样东西与每家店各存一个快衰减的厌倦存量和一个慢衰减的习惯存量，腻线与顺口线分别判定；人物声明的两个四档档位决定每份的增量 | [交换引擎](02-exchange-engine.md)「吃腻与吃顺口」；半衰期与档位数值是未经真实运行校准的实验假设 |
```

#### 总体架构 `docs/design/01-architecture.md`「检查点、恢复与反事实分支」

```markdown
现句（第 148 行）：结构版本 `WORLD_SCHEMA_VERSION = 19`）、全体数字人工作区及恢复所需材料。

改为：结构版本 `WORLD_SCHEMA_VERSION = 20`）、全体数字人工作区及恢复所需材料。
```

#### 资源引擎 `docs/design/03-resource-engine.md`「环境目录文件」

```markdown
现句（第 31 行）：`format_version: 8`、环境身份和版本、`rules_version: 8`、

改为：`format_version: 8`、环境身份和版本、`rules_version: 9`、
```

```markdown
现句（第 40 行）：规则版本 `RULES_VERSION` 是 `8`（定义于 `exchange_engine/definitions/constants.py`），目录格式 `format_version` 是 `8`；这两个号只在本节维护，直接拒绝规则版本 `7` 及更早的环境包。

改为：规则版本 `RULES_VERSION` 是 `9`（定义于 `exchange_engine/definitions/constants.py`），目录格式 `format_version` 是 `8`；这两个号只在本节维护，直接拒绝规则版本 `8` 及更早的环境包。
```

目录文件不加任何字段，`format_version` 不升。

#### 行为分析工具 `docs/design/07-evaluation.md`「输入」

```markdown
现句（第 115 行）：对应 `RUN_MANIFEST_SCHEMA_VERSION = 10` 与 `EXPORT_SCHEMA_VERSION = 11`）

改为：对应 `RUN_MANIFEST_SCHEMA_VERSION = 10` 与 `EXPORT_SCHEMA_VERSION = 12`）
```

试点指标的「做饭活动」「食材包」两行照旧在导出事件上独立推导（M11 的独立性要求），`reset_to_cap` 与 `consume_on_start` 事件不变，不改。

### 用户手册

#### `docs/manual/personas.md`

「一份完整的例子」：

```markdown
现句（第 15 行）：schema_version = 3

改为：schema_version = 4
```

```markdown
现句（第 67 行）：media = ["长视频", "短视频"]

改为：media = ["长视频", "短视频"]
repeat_fatigue = "medium"
familiar_attachment = "medium"
```

「每一栏填什么」：

```markdown
现句（第 90 行）：| `schema_version` | 是 | 写 `3` | 加载 |

改为：| `schema_version` | 是 | 写 `4` | 加载 |
```

```markdown
现句（第 109 行）：| `tastes` | 是 | 三个数组都要写，可以是空数组 | 人物看到的口味 |

改为：| `tastes` | 是 | 三个数组都要写，可以是空数组；`repeat_fatigue`、`familiar_attachment` 各写 `none`、`low`、`medium`、`high` 之一，没有缺省值 | 人物看到的口味；吃腻与吃顺口的快慢 |
```

「关系、习惯与口味」：在「口味的三个数组分别是……运行照常进行。」那一段之后新起下面几段，照写：

```markdown
口味里另有两个档位，都必须写，没有缺省值：`repeat_fatigue`（重样厌倦度）说同一样东西吃多了多快觉得腻，`familiar_attachment`（熟店依恋度）说同一样东西多快吃成常吃顺口的。各写 `none`、`low`、`medium`、`high` 之一，写别的词时 `worldmock validate` 以 `PERSONA_INVALID` 拒绝，原因是 `tastes.repeat_fatigue: Input should be 'none', 'low', 'medium' or 'high'`。人物每次唤醒都在人设里读到所填那一档的一句话，每一档写成哪句话见[人物](../design/06-agent.md)「人物身份与画像」的两个口味档位表。

两个档位合起来决定人物是哪类吃客。同一份午饭天天点，三类人会这样：

| 哪类人 | 重样厌倦度 | 熟店依恋度 | 同一份午饭天天点，会发生什么 |
| --- | :---: | :---: | --- |
| 死忠守旧客 | `none` | `high` | 从不觉得腻；第三天起这一样标成「常吃顺口」，一直顺口下去 |
| 日常轮换客 | `medium` | `medium` | 第三天午饭前就觉得腻，这天换别的，第四天就不腻了；改成每三天吃一回、吃上四五周之后，吃完第二天腻，再过一天又标回「常吃顺口」 |
| 喜新尝鲜客 | `high` | `none` | 第二天就腻；任何东西都不会变成常吃的 |

如果人物一腻就不吃这一样、不腻了再吃，稳定下来的节奏是：低档三天里吃两天，中档隔一天吃一回，高档三天吃一回。腻和顺口只是体感：引擎不拒绝下单，不少给热量，吃不吃、换不换由人物自己定；吃到腻的那一份略增放松需要，吃到顺口的那一份略减，数额见[交换引擎](../design/02-exchange-engine.md)「吃腻与吃顺口」。同一家店换着样点也会慢慢腻，只是比同一样东西慢，按多少算见[交换引擎](../design/02-exchange-engine.md)「吃腻与吃顺口」。

重样厌倦度同时管外卖和家里的饭。在家做饭用了食材包的，按那份食材包认，换着食材包做不会腻；没用食材包的饭按那件事的标题认，例如「做早餐」「一家人吃午饭」。天天在家吃同一顿的人会这样：

| 重样厌倦度 | 照旧天天吃 | 一腻就不在家吃这一顿 |
| :---: | --- | --- |
| 低 | 第五天起几乎顿顿是腻着吃的 | 三天里在家吃两天 |
| 中 | 第三天起 | 隔一天在家吃一回 |
| 高 | 第二天起 | 三天在家吃一回 |

一个外卖上爱换口味、早饭却天天在家吃的人，两个档位表达不出来，只能在两头里取一头。
```

```markdown
现句（第 143 行）：身份、当前处境、作息、习惯、口味、应对方式和关系会拼成一段卡片文本，这段文本不能超过 600 个汉字。

改为：身份、当前处境、作息、习惯、口味、应对方式和关系会拼成一段卡片文本，这段文本不能超过 600 个汉字；两个口味档位的两句话在口味之后另占一行「同一样东西：……。……。」，这一行最多 67 个汉字（两档都写 `low` 时），也算在里面。
```

#### `docs/manual/resources.md`

```markdown
现句（第 40 行）：| 规则与格式版本 | `manifest.json` 的 `format_version` 与 `rules_version` 均写 `8` |

改为：| 规则与格式版本 | `manifest.json` 的 `format_version` 写 `8`，`rules_version` 写 `9` |
```

```markdown
现句（第 473 行）：  "rules_version": 8

改为：  "rules_version": 9
```

```markdown
现句（第 495 行）：| `RULES_VERSION_MISMATCH` | 清单的 `rules_version` 不是 `8` | 把 `manifest.json` 的 `format_version` 和 `rules_version` 都改成 `8`，按当前格式修正目录并刷新清单 |

改为：| `RULES_VERSION_MISMATCH` | 清单的 `rules_version` 不是 `9` | 把 `manifest.json` 的 `rules_version` 改成 `9`（`format_version` 仍写 `8`），按当前格式修正目录并刷新清单 |
```

第 373 行「食材溯源与饭点饥饿线」一条不改：结果与零点计划里写出的食材包句与改动前逐字相同。

#### `docs/manual/evaluation.md`

```markdown
现句（第 8 行）：（导出格式版本 `EXPORT_SCHEMA_VERSION = 11`）

改为：（导出格式版本 `EXPORT_SCHEMA_VERSION = 12`）
```

```markdown
现句（第 9 行）：导出清单同步冻结为运行清单 v10（`model_identity`、`persona_sha256s`）与 `EXPORT_SCHEMA_VERSION = 11`；

改为：导出清单同步冻结为运行清单 v10（`model_identity`、`persona_sha256s`）与 `EXPORT_SCHEMA_VERSION = 12`；
```

### 版本号一览

| 结构号 | 唯一维护处 | 基线 | 改后 | 依据 |
| --- | --- | :---: | :---: | --- |
| 规则版本 `RULES_VERSION` | 03「环境目录文件」 | 8 | 9 | 新增口味规则常数，随规则版本绑定 |
| 人物声明 `schema_version` | 08「人物声明」 | 3 | 4 | `tastes` 多两个必填字段 |
| 世界状态 `WORLD_SCHEMA_VERSION` | 09「单一状态归属」 | 19 | 20 | 人物多 `taste_table`、`kit_resets`，活动多 `kit` |
| 导出 `EXPORT_SCHEMA_VERSION` | 05「完整导出认证」 | 11 | 12 | 收货行与活动行字段集合变了（09「一个结构号只守一种结构」） |
| 运行清单 `RUN_MANIFEST_SCHEMA_VERSION` | 09「单一状态归属」 | 10 | 10 | 顶层字段与 `ModelIdentity` 结构不变，只有指纹取值变 |
| 质量报告 `schema_version` | 05「完整导出认证」 | 13 | 13 | 键集不变 |
| 目录格式 `format_version` | 03「环境目录文件」 | 8 | 8 | 目录文件不加字段 |
| 运行配置 `schema_version` | 08「运行配置」 | 5 | 5 | `config.toml` 不变 |

复述这些号的句子都在上文逐处列出（00、01、04、05、06、07、09 与三份手册）。已有运行因代码身份与结构号不同不能恢复或重放，这是既有约定，不写迁移。

### 其余版本句与种子句

#### 运行装配 `docs/design/10-runtime.md`

```markdown
现句（第 88 行，步序表第 7 步）：写一个共同检查点（封存全员工作区与最新 `WorldState` v19，含 `assistant_threads`、`day_session` 与 `suspended_loop`）

改为：写一个共同检查点（封存全员工作区与最新 `WorldState` v20，含 `assistant_threads`、`day_session` 与 `suspended_loop`）
```

#### `docs/manual/evaluation.md` 第 41 行

```markdown
现句：命令先按运行清单 v10（`ModelIdentity`）、导出 v11 与质量报告 v13 认证导出，

改为：命令先按运行清单 v10（`ModelIdentity`）、导出 v12 与质量报告 v13 认证导出，
```

#### `docs/manual/runtime.md`

```markdown
现句（第 82 行）：唯一整数 `seed` 控制地图、天气、内容、功能 app、购买时长、搜索时长（`search-duration:{action_id}`）、搜索默认下单 app（`search-app:{action_id}`）、个人助手咨询时长（`assistant-duration:{action_id}`）与推送。

改为：唯一整数 `seed` 控制地图、天气、内容、功能 app、购买时长、搜索时长（`search-duration:{action_id}`）、搜索默认下单 app（`search-app:{action_id}`）、搜索候选次序（`search-order:{action_id}:{goods_id}`）、个人助手咨询时长（`assistant-duration:{action_id}`）与推送。
```

## 接口约定

下面是两个以上实现轨道共同依赖的名字。名字、签名、键、取值与固定原文以本章为准；每个名字只由「归属轨道」一列的轨道定义，其余轨道照本章调用，不另写副本、不加兼容入口。轨道的划分见「实施分轨」。

### 基础名字与状态模型

| 名字 | 归属文件 | 归属轨道 | 定义 | 使用的轨道 |
| --- | --- | :---: | --- | --- |
| `ReliefLevel` | `exchange_engine/definitions/types.py` | A | `Literal["none", "low", "medium", "high"]`，原名原值从 `resource_engine/catalog/models.py` 迁来 | A（目录模型、`taste.py`、`palate.py`）、D（`Tastes`、`persona_text.py`） |
| `FOOD_GOODS_CATEGORIES` | 同上 | A | `frozenset({"meal", "snack", "drink"})`，从 `observation/memory/categories.py` 迁来（那里的定义由 C 删除） | A、B（收货）、C（`categories.py`、`days.py`、`settled_text.py`）、F（认证） |
| `TasteFeeling` | 同上 | A | `Literal["fatigued", "familiar"]` | A |
| `PalateVerdict` | 同上 | A | `Literal["fatigued", "store_fatigued", "familiar"]` | A、C（`labels.py` 表键）、F（`valid_palate`） |
| 十二个口味常数 | `exchange_engine/definitions/constants.py` | A | `TASTE_FATIGUE_HALF_LIFE_SECONDS`、`TASTE_HABIT_HALF_LIFE_SECONDS`、`TASTE_FATIGUE_PER_PORTION`、`TASTE_HABIT_PER_PORTION`、`TASTE_QUALITY_WEIGHTS`、`TASTE_UNRATED_QUALITY`、`TASTE_ITEM_COEFFICIENT`、`TASTE_STORE_COEFFICIENT`、`TASTE_FATIGUE_LINE`、`TASTE_FAMILIAR_LINE`、`PALATE_FATIGUE_RELAXATION`、`PALATE_FAMILIAR_RELAXATION`，取值见「口味规则与口味表」 | A；测试 |
| `RULES_VERSION = 9` | 同上 | A | 由 8 升到 9 | F（夹具清单） |
| `TasteStocks(fatigue, habit)` 与 `decayed_stocks`、`fed_stocks`、`taste_feeling`、`palate_verdict`、`palate_relaxation` | `exchange_engine/commerce/taste.py`（新） | A | 签名见「纯函数」 | A |
| `Catalog.kit_goods() -> frozenset[str]` | `resource_engine/catalog/models.py` | A | `kit_states()` 各状态 `reset_on_goods` 的并 | A（`goods_palate`）、C（`category_book`） |
| `TasteRow{fatigue_stock, habit_stock, last_eaten_at}`、`TasteTable{goods, contents, stores}`、`AgentState.taste_table` | `state/world/agent.py` | A | 冻结模型，见「口味表的状态模型」 | B、C、E、F 的测试 |
| `KitUse{goods_id, received_at}` | `state/world/activity.py` | A | `FrozenModel`，两项必填、同空或同不空；同空是家里原有的食材 | B（`_record_kit`、`_use_kit`）、C（读者、`kit_phrase`） |
| `ActivityState.kit: KitUse \| None = None` | 同上 | A | 顶层字段，接在 `travel_method_id` 之后 | B（写）、C（读）、F（导出活动行随快照多 `kit`） |
| `AgentState.kit_resets: dict[str, KitUse]` | `state/world/agent.py` | A | 以食材包状态名为键，值必带商品（`validate_kit_resets`） | B |
| `WORLD_SCHEMA_VERSION = 20` | `state/world/world.py` | A | 由 19 升到 20 | F 的测试 |
| `PALATE_ROW_PHRASES`、`PALATE_TAILS`、`PALATE_LIST_LIMIT = 3`、`palate_words(text, category) -> str`、`palate_variants(table) -> tuple[str, ...]` | `state/observation/labels.py` | C | 见「人物看到什么」「文字的唯一出处」 | A（`PALATE_LIST_LIMIT`）、C、D（Schema 取值闭集与上限）、E（`public_goods_row`） |
| `REPEAT_FATIGUE_TEXTS`、`FAMILIAR_ATTACHMENT_TEXTS` | `configuration/persona/persona_text.py` | D | `MappingProxyType`，键是四档，值是提案表格原文 | D |
| `Tastes.repeat_fatigue`、`Tastes.familiar_attachment: ReliefLevel`（必填）；`PersonaConfig.schema_version: Literal[4]` | `configuration/inputs/models.py` | D | 接在 `media` 之后，没有缺省值 | A（`settle_portion` 读）、B（经 `persona_by_id` 传入）、F（夹具） |

### 口味表读写 `simulation_engine/body/palate.py`（轨道 A）

| 名字 | 签名 | 约定 |
| --- | --- | --- |
| `PALATE_CAUSE` | `"palate:verdict"` | 胃口那一笔分录的原因，只在这里定义 |
| `Portion` | `Portion(kind: Literal["goods", "contents"], key: str, store_id: str \| None, quality: GoodsQuality \| None)` | 调用方一律用关键字参数构造 |
| `stocks_at` | `stocks_at(row: TasteRow \| None, now: int) -> TasteStocks` | 只读；`None` 得 `TasteStocks(0.0, 0.0)` |
| `settle_portion` | `settle_portion(agent: AgentState, tastes: Tastes, portion: Portion, now: int) -> tuple[AgentState, dict \| None, list[dict]]` | 返回（新人物，`None` 或 `{"verdict", "provided", "applied"}`，零条或一条分录字典） |
| `palate_lists` | `palate_lists(agent: AgentState, catalog: Catalog, now: int) -> dict[str, list[str]]` | 恰两键 `fatigued`、`familiar`，各至多 `PALATE_LIST_LIMIT` 个名称 |
| `goods_palate` | `goods_palate(agent: AgentState, catalog: Catalog, row: Mapping[str, Any], now: int) -> str \| None` | 读 `row["goods_id"]`、`row["store_id"]`、`row["category"]`；返回 `fatigued`、`store_fatigued`、`familiar`、`untried` 或 `None` |

### 写入点与读者的签名（轨道 B、C、E）

| 名字 | 归属 | 改后签名或行为 |
| --- | :---: | --- |
| `settle_receipt(state, context, order_id) -> ReceiptOutcome` | B | 签名不变；食品、零食、饮料的收货事件 `data` 多 `palate` |
| `InteractivityRuntime.settle_completion(state, activity, evidence)` | B | 签名不变；`completion_effects` 为对象时恰四个成员 |
| `InteractivityRuntime.start(...)` | B | 返回存了 `kit` 的那一份活动 `changed.activities[activity.activity_id]` |
| `reset_on_receipt(state, catalog, receipt)` | B | 签名不变；重置食材包状态时写 `kit_resets` |
| `public_result(result, inputs)` | C | 去掉 `kits` 参数；沙盒（`sandbox.py` 两处）与合并（`merger.py` 一处）改为两个参数 |
| `progress_view(context, store, published)`、`tool_call_record(context, request, result)` | C | 去掉 `kits` 参数 |
| `agent_events(store, agent_id) -> AgentEvents` | C | 去掉 `states` 参数；`AgentEvents` 去掉 `kits`、多 `meal_palates: dict[str, tuple[str, ...]]` |
| `ActivityFacts(pauses, endings, app_progress)` | C | 三个字段 |
| `activity_sentence(context, activity, pauses=(), app_progress=None) -> str` | C | 去掉 `kits`；`activity.kit` 不为空时接完整式食材包句 |
| `kit_phrase(kit: KitUse, catalog, timezone, short) -> str` | C | 输出不变，`KitUse` 改从 `worldmock.state.world.activity` 导入 |
| `receipt_palate(data) -> dict[str, str]`、`meal_palates(events, previous) -> dict[str, tuple[str, ...]]` | C | `settled_text.py` 新增；`receipt_phrase(fields)` 在有 `palate` 键时接半句 |
| `answer_goods_rows(inputs, state, origin, goods_ids, scoped_app_id) -> list[dict]` | E | `search_activity.py` 新增；`_apply_one_search` 与 `assistant_activity._apply_one_assistant` 用它 |
| `public_goods_row(row)` | E | 读 `row["palate"]`（不用 `.get`），不为空时在 `product` 之后写公开键 `palate` |
| `valid_palate(value, store_sold: bool) -> bool` | F | `recording_engine/events/models.py` 新增，认证与完成效果合同共用 |

### 事件、快照与提示层的键

| 载体 | 键 | 取值 | 写者 | 读者 |
| --- | --- | --- | :---: | --- |
| `goods_received.data` | `palate` | 食品、零食、饮料的收货恒带（四种履约）：`null` 或恰 `{verdict, provided, applied}`；品类 `goods` 不带 | B | C（`receipt_palate`）、F（收货行、认证） |
| `goods_received.data.resource_flows` | 末尾一条胃口分录 | `{resource: "relaxation_need", owner: "agent:{id}", direction: "source"（腻）或 "drain"（顺口）, amount: palate.applied, cause: "palate:verdict"}`，只在 `applied > 0` 时有 | B | F |
| `goods_received.data` | `provided`、`applied`、`efficiency` | 含义不变：只描述这一份原有的效果，不含胃口那一笔 | B | F（质量报告、收货行） |
| `activity_progress.data.content.completion_effects` | 第四个成员 `palate` | `food` 为 `null` 时为 `null`；否则 `null` 或 `{verdict: "fatigued" 或 "familiar", provided, applied}` | B | C（`meal_palates`）、F（`_validate_completion_effects`） |
| `activity_progress.resource_flows` | 胃口分录 | 排在完成效果三个成员的分录之后、缓冲里其余分录之前 | B | F |
| `activity.data["answer"]["goods_rows"][*]`（机器行） | `palate` | `"fatigued"`、`"store_fatigued"`、`"familiar"`、`"untried"` 或 `null`；只在完结交还人物的行上有 | E | E（公开投影）、F（导出照搬，无读者） |
| 搜索结果行与个人助手商品卡片（公开行） | `palate` | 可选，排在 `product` 之后，七个写法之一 | E | D（`_SEARCH_ROW` 取值闭集） |
| 进度层 `receipt` 记录 | `palate` | 可选，六个半句写法之一（不带前导「，」） | C | D（Schema） |
| 环境层 | `palate` | 顶层键，排在 `body` 之后：`{"fatigued": [至多 3 个名称], "familiar": [至多 3 个名称]}`，总是出现 | C | D（`ENVIRONMENT_LAYER_SCHEMA`）、C（差量元组） |
| 人设层 `tastes` | `repeat_fatigue`、`familiar_attachment` | 接在 `media` 之后，值是所填那一档的一句话 | D | D（`_TASTES` Schema） |
| 活动快照、`activities.jsonl` 行 | `kit` | `null` 或 `{goods_id, received_at}` | B（开始时写） | C、F |
| 随机键 | `search-order:{action_id}:{goods_id}` | 每件候选取这条流的第一个 `random()` | E | — |

### 共用的测试帮手

| 名字 | 归属文件 | 归属轨道 | 定义 | 使用的轨道 |
| --- | --- | :---: | --- | --- |
| `stage_taste_table(engine, table: TasteTable, agent_id: int = 1) -> None` | `tests/life/current_world.py` | C | 同 `stage_moment` 提交一份世界副本，只把这位人物的 `taste_table` 换成 `table`，写一条 `test_world_staged` 环境事件，不改时刻与位置 | B（`test_location_meal.py`）、C、E（`test_diet_isolation.py`） |

### 固定原文

变异台账（轨道 G）按「验收」「源码变异台账」登记的原文在所属符号内恰出现一次。实现轨道必须逐字写出这些行、各占一个物理行；台账表的「符号」「原文」两列就是对各轨道的约束。轨道 C 在 `environment_layer` 返回的字典里把 `"palate": palate_lists(context.agent, context.catalog, context.state.current_time),` 单独写成一行；轨道 E 在 `_matching_goods_rows` 里把 `draw = _search_order_draw(state.random_state, task.action_id, goods_id)` 与 `rows.append(((not row["available"], draw, goods_id), row))` 写成两行。

## 改动文件清单

路径相对于 WorldMock 仓库，表中同目录文件并列。先在所属设计章节改正文（「设计文档改动」），再按这些职责改代码。测试文件见「验收」「测试文件清单」。

| 所属设计 | 生产文件与输入 | 具体改动 |
| --- | --- | --- |
| [交换引擎](../../design/02-exchange-engine.md) | `src/worldmock/exchange_engine/definitions/{constants,types}.py`、`exchange_engine/commerce/taste.py`（新） | 十二个口味常数，`RULES_VERSION` 9；`ReliefLevel`、`FOOD_GOODS_CATEGORIES` 迁入，新增 `TasteFeeling`、`PalateVerdict`；两个存量的换算、一份的结算、两条线、一份的胃口结论与放松一笔的纯函数 |
| [资源引擎](../../design/03-resource-engine.md)、[环境作者手册](../../manual/resources.md) | `src/worldmock/resource_engine/catalog/models.py`；`tests/fixtures/{dataset-environment,multi-agent-environment}/catalog/manifest.json` | `ReliefLevel` 改为导入，新增 `Catalog.kit_goods()`；两份夹具清单 `rules_version` 9 并刷新 `catalog_content_sha256`，目录 JSONL 不改 |
| [模拟引擎](../../design/04-simulation-engine.md) | `src/worldmock/simulation_engine/body/palate.py`（新）；`commerce/fulfillment/receipt.py`；`activities/content/{interact,completion_effects}.py`；`scheduling/callbacks/callbacks.py`；`scheduling/clock/rhythm.py`；`activities/search/{search_catalog,search_activity}.py`；`activities/assistant/{assistant_activity,assistant_context}.py`；`decisions/{sandbox,merger}.py`（均在 `simulation_engine/`） | 口味表读写与吃下一份；收货与做完供餐的事各吃一份；收到食材包记下、开始做饭抄进活动；不适脉冲对着两者中较大的放松需要；搜索候选按随机键打散；交还人物的商品行附结论代码；沙盒与合并的 `public_result` 两个参数；个人助手上下文的 `agent_events` 两个参数 |
| [记录引擎](../../design/05-recording-engine.md)、[评估手册](../../manual/evaluation.md) | `src/worldmock/recording_engine/export/export.py`、`events/models.py`、`projections/commerce/purchases.py`、`validation/invariants.py`、`projections/activities/app_usage.py`（均在 `recording_engine/`） | `EXPORT_SCHEMA_VERSION` 12；`valid_palate`；收货行沿用事件的 `palate`；收货认证与完成效果合同查胃口结论 |
| [人物](../../design/06-agent.md)、[人物手册](../../manual/personas.md) | `src/worldmock/state/observation/labels.py`；`simulation_engine/observation/wording/settled_text.py`、`observation/layers/{result_projection,progress_layer,observe,memory_layer,environment_layer,search_projection}.py`、`observation/memory/{entries,days,categories}.py`、`scheduling/plans/day_plan_inputs.py`、`evidence/memory_digest.py`（均在 `simulation_engine/`）；`agents/prompt/{prompt_schemas,life_prompt,life_persona}.py`；`configuration/persona/persona_text.py`；`tests/fixtures/viewer-context.json`（测试阶段重录） | 胃口文字的唯一出处；环境层 `palate` 与差量；结果行短语；收货句与做完那一行的半句；人设层两句话与卡片文本一行；系统层第 23 条；日回顾模板一句；食材包的六处读者改读活动里的 `kit`，删除事后推导 |
| [配置](../../design/08-configuration.md)、[人物手册](../../manual/personas.md)、[运行手册](../../manual/runtime.md) | `src/worldmock/configuration/inputs/models.py`；`tests/fixtures/dataset-environment/personas/persona_1.toml`、`tests/fixtures/multi-agent-environment/personas/{persona_1,persona_2}.toml` | `Tastes` 两个必填档位，`PersonaConfig.schema_version` 4；三份夹具人物 `schema_version = 4` 并写两个 `"none"`；随机键 `search-order` 写进设计与运行手册 |
| [状态与序列化](../../design/09-io-formats.md) | `src/worldmock/state/world/{agent,activity,world}.py`；`tests/fixtures/{dayrun-activity-baseline,dayrun-callback-baseline}.json`（测试阶段重冻） | `TasteRow`、`TasteTable`、`AgentState.taste_table`、`AgentState.kit_resets`、`KitUse`、`ActivityState.kit`；`WORLD_SCHEMA_VERSION` 20 |
| [概述](../../design/00-overview.md)、[总体架构](../../design/01-architecture.md)、[评估](../../design/07-evaluation.md)、[运行装配](../../design/10-runtime.md) | — | 概述的一句与背书表一行；世界版本 20、导出版本 12 的复述句 |

不改：`tools/run-viewer-context.js` 与查看器其余代码、`tools/analysis/memory_pilot.py`、`docs/design/07-evaluation.md` 的「做饭活动」「食材包」定义、`simulation_engine/activities/lifecycle/activity_validation.py`、`callbacks.validate_callback_states`、`completion_effects.settle_completion_effects` 的签名与三个成员、`projection.py`、`felt.py`、`schedule.py`、`day_session.py`、`agent_loop.py`、`life_agent.py`、`prompt_capacity.py`、`narration.py`、`assistant_projection.py`、`footprint_queries.py`、`experiences.py`、`life_memory.py`、`search_prompt.py`、`assistant_prompt.py`、`state/interaction/{search_requests,requests}.py`、`scripts/render_day.py`、`docs/INDEX.md`、`README.md`、`docs/manual/rules.md`。

## 实施分轨

七条轨道并行实施。下表每个要改的文件（设计文档、手册、生产代码、夹具、测试）恰属于一条轨道；一个测试文件里因几条轨道的改动而要改的断言，全部由拥有它的那条轨道按本规格写。各轨道只改自己的文件，用到别人的名字时照「接口约定」调用；轨道之间不需要互相沟通。全部轨道完成后进入测试阶段：夹具清单之外的整日基线重冻与查看器样例重录不属于任何轨道，在测试阶段按「验收」「测试阶段」做；之后跑全量测试，再做一遍审查与修正。

| 轨道 | 范围 |
| :---: | --- |
| A 口味规则、状态与口味表 | 交换引擎的常数、类型与纯函数；目录模型里的 `ReliefLevel` 导入与 `kit_goods`；人物与活动的新状态模型与世界结构号；`palate.py` 全部读写函数；不适脉冲 |
| B 写入点与所用的食材包 | 收货结算与做完供餐的事各吃一份；收到食材包时记下、开始做饭时抄进活动 |
| C 人物看到的文字与记忆 | 胃口文字的唯一出处；环境层 `palate` 与差量；收货句与做完那一行的半句；日回顾模板；食材包的六处读者改读活动的 `kit`，删除事后推导 |
| D 人物声明、人设与提示 | 两个档位的声明与拒绝；人设层两句话与卡片文本一行；系统层第 23 条；提示 Schema |
| E 搜索次序与结果行 | 搜索候选按随机键打散；交还人物的商品行与卡片附结论；公开行写短语 |
| F 记录、导出、版本与夹具 | 导出结构号；收货行与认证；完成效果合同；夹具人物与夹具清单；版本钉 |
| G 设计文档、手册与工程台账 | 全部设计正文与手册的改动；源码变异台账；单一归宿登记 |

### 轨道 A：口味规则、状态与口味表

- 生产：`src/worldmock/exchange_engine/definitions/constants.py`、`src/worldmock/exchange_engine/definitions/types.py`、`src/worldmock/exchange_engine/commerce/taste.py`（新）、`src/worldmock/resource_engine/catalog/models.py`、`src/worldmock/state/world/agent.py`、`src/worldmock/state/world/activity.py`、`src/worldmock/state/world/world.py`、`src/worldmock/simulation_engine/body/palate.py`（新）、`src/worldmock/simulation_engine/scheduling/clock/rhythm.py`。
- 测试：`tests/unit/exchange/test_constants.py`、`tests/unit/exchange/test_types.py`、`tests/unit/exchange/test_taste_rules.py`（新）、`tests/unit/life/test_palate_portion.py`（新）、`tests/unit/life/test_taste_table.py`（新）、`tests/unit/life/test_palate_lists.py`（新）、`tests/unit/life/test_environment_contract_gaps.py`、`tests/unit/life/test_persisted_lifecycle_shape.py`、`tests/unit/catalog/test_food_states.py`、`tests/unit/runtime/test_decision_round_types.py`、`tests/integration/life/test_state_serialization.py`、`tests/integration/life/test_constant_table_runtime.py`。
- 完成的标志：「口味规则与口味表」的全部代码与「验收」里归 A 的用例都写出；`palate.py` 的读一侧在这条轨道里写全（环境层与结果行的调用方在 C、E）。

### 轨道 B：写入点与所用的食材包

- 生产：`src/worldmock/simulation_engine/commerce/fulfillment/receipt.py`、`src/worldmock/simulation_engine/activities/content/interact.py`、`src/worldmock/simulation_engine/activities/content/completion_effects.py`、`src/worldmock/simulation_engine/scheduling/callbacks/callbacks.py`。
- 测试：`tests/integration/life/test_palate_receipts.py`（新）、`tests/integration/life/test_palate_meals.py`（新）、`tests/integration/life/test_grocery_cooking.py`、`tests/integration/life/test_location_meal.py`、`tests/unit/life/test_callbacks.py`。
- 完成的标志：「写入点」三节的代码都写出；`test_location_meal.py` 里同时写好「人物看到什么」的做完那一行半句用例。

### 轨道 C：人物看到的文字与记忆

- 生产：`src/worldmock/state/observation/labels.py`、`src/worldmock/simulation_engine/observation/wording/settled_text.py`、`src/worldmock/simulation_engine/observation/layers/result_projection.py`、`src/worldmock/simulation_engine/observation/layers/progress_layer.py`、`src/worldmock/simulation_engine/observation/layers/observe.py`、`src/worldmock/simulation_engine/observation/layers/memory_layer.py`、`src/worldmock/simulation_engine/observation/layers/environment_layer.py`、`src/worldmock/simulation_engine/observation/memory/entries.py`、`src/worldmock/simulation_engine/observation/memory/days.py`、`src/worldmock/simulation_engine/observation/memory/categories.py`、`src/worldmock/simulation_engine/scheduling/plans/day_plan_inputs.py`、`src/worldmock/simulation_engine/activities/assistant/assistant_context.py`、`src/worldmock/simulation_engine/decisions/sandbox.py`、`src/worldmock/simulation_engine/decisions/merger.py`、`src/worldmock/simulation_engine/evidence/memory_digest.py`。
- 测试与帮手：`tests/life/current_world.py`（新增 `stage_taste_table`）、`tests/unit/life/test_palate_wording.py`（新）、`tests/integration/life/test_palate_layer.py`（新）、`tests/integration/life/test_diet_repetition.py`（新）、`tests/unit/life/test_kit_sentence.py`、`tests/unit/life/test_shared_observation_contract.py`、`tests/unit/life/test_memory_progress_contract.py`、`tests/unit/life/test_result_contents.py`、`tests/unit/life/test_search_rules.py`、`tests/unit/life/test_today_entry_events.py`、`tests/unit/life/test_lookup_targets_and_gate.py`、`tests/unit/life/test_memory_digest_output.py`、`tests/unit/memory/test_categories.py`、`tests/integration/life/test_result_contents.py`、`tests/integration/life/test_app_opening.py`、`tests/integration/life/test_autoplay_display.py`、`tests/integration/life/test_carried_records.py`、`tests/integration/life/test_content_start_evidence.py`、`tests/integration/life/test_progress_bounds.py`、`tests/integration/life/test_day_plan_arrangement.py`、`tests/integration/start_interfaces/test_purchase_prefer.py`。

### 轨道 D：人物声明、人设与提示

- 生产：`src/worldmock/configuration/inputs/models.py`、`src/worldmock/configuration/persona/persona_text.py`、`src/worldmock/agents/prompt/prompt_schemas.py`、`src/worldmock/agents/prompt/life_prompt.py`、`src/worldmock/agents/prompt/life_persona.py`。
- 测试与帮手：`tests/life/persona_inputs.py`、`tests/unit/test_environment_inputs.py`、`tests/unit/test_input_warnings.py`、`tests/unit/test_environment_engine_admission.py`、`tests/unit/profile/test_textgen.py`、`tests/unit/start_interfaces/test_persona_and_memory_schemas.py`、`tests/unit/start_interfaces/test_system_layer_text.py`、`tests/unit/life/test_environment_layer_schema.py`、`tests/unit/agent_protocol/test_assistant_prompt.py`、`tests/unit/agents/test_day_session_and_compaction.py`、`tests/integration/runtime/test_persona_profile.py`、`tests/integration/runtime/test_assistant_prompt_contract.py`、`tests/integration/life/test_instant_fulfillment_and_gain.py`。

### 轨道 E：搜索次序与结果行

- 生产：`src/worldmock/simulation_engine/activities/search/search_catalog.py`、`src/worldmock/simulation_engine/activities/search/search_activity.py`、`src/worldmock/simulation_engine/activities/assistant/assistant_activity.py`、`src/worldmock/simulation_engine/observation/layers/search_projection.py`。
- 测试：`tests/integration/life/test_search_order.py`（新）、`tests/integration/runtime/test_diet_isolation.py`（新）、`tests/unit/life/test_assistant_rules.py`、`tests/integration/life/test_search_answer.py`、`tests/integration/life/test_search_activity.py`、`tests/integration/life/test_progress_layer_schema.py`、`tests/integration/runtime/test_search_session_flow.py`、`tests/integration/runtime/test_search_prompt_contract.py`。

### 轨道 F：记录、导出、版本与夹具

- 生产：`src/worldmock/recording_engine/export/export.py`、`src/worldmock/recording_engine/events/models.py`、`src/worldmock/recording_engine/projections/commerce/purchases.py`、`src/worldmock/recording_engine/validation/invariants.py`、`src/worldmock/recording_engine/projections/activities/app_usage.py`。
- 夹具：`tests/fixtures/dataset-environment/personas/persona_1.toml`、`tests/fixtures/multi-agent-environment/personas/persona_1.toml`、`tests/fixtures/multi-agent-environment/personas/persona_2.toml`、`tests/fixtures/dataset-environment/catalog/manifest.json`、`tests/fixtures/multi-agent-environment/catalog/manifest.json`（清单只改 `rules_version` 并用 `.work/diet-spec/tools/bump_fixture_manifests.py` 刷新摘要）。
- 测试：`tests/unit/footprints/test_palate_evidence.py`（新）、`tests/unit/footprints/test_receipt_palate.py`（新）、`tests/unit/footprints/test_app_usage.py`、`tests/unit/footprints/test_purchases.py`、`tests/unit/footprints/test_branch_coverage.py`、`tests/integration/footprints/test_palate_export.py`（新）、`tests/integration/footprints/test_acs_invariants.py`、`tests/integration/footprints/test_acs_export.py`、`tests/integration/footprints/test_assistant_export.py`、`tests/integration/footprints/test_autoplay_export.py`、`tests/integration/footprints/test_phone_record_export.py`、`tests/integration/footprints/test_search_export.py`、`tests/unit/catalog/test_manifest_version.py`、`tests/unit/catalog/test_identity.py`、`tests/unit/catalog/test_loader.py`、`tests/unit/catalog/test_dataset_negative_contract.py`、`tests/unit/engineering/test_freeze_rrs_baseline.py`、`tests/integration/runtime/test_environment_identity.py`、`tests/system/environment/test_validation.py`、`tests/system/lifecycle/test_run_manifest.py`、`tests/system/lifecycle/test_complete_day_baseline.py`、`tests/system/lifecycle/test_complete_day_scripts.py`。

### 轨道 G：设计文档、手册与工程台账

- 设计与手册：`docs/design/00-overview.md`、`docs/design/01-architecture.md`、`docs/design/02-exchange-engine.md`、`docs/design/03-resource-engine.md`、`docs/design/04-simulation-engine.md`、`docs/design/05-recording-engine.md`、`docs/design/06-agent.md`、`docs/design/07-evaluation.md`、`docs/design/08-configuration.md`、`docs/design/09-io-formats.md`、`docs/design/10-runtime.md`、`docs/manual/personas.md`、`docs/manual/resources.md`、`docs/manual/evaluation.md`、`docs/manual/runtime.md`。
- 工程：`tests/dataset_acceptance.py`（「验收」「源码变异台账」全部条目，原文逐字照抄）、`tests/unit/engineering/test_single_source.py`（「验收」「单一归宿登记」）。
- 完成的标志：「设计文档改动」逐条落进正文；文档门禁与设计构建在测试阶段第 2 步与全量测试一起跑，轨道内不运行。

### 测试阶段（不属于任何轨道）

1. 全部轨道合入之后，按「验收」「测试阶段：基线重冻与查看器样例重录」核对夹具目录清单、重算生活提示指纹并写进三处钉值、重冻两份整日基线、重录查看器样例（离线，不计费）。
2. 跑全量测试与门禁（风格、覆盖、文档、设计构建、变异台账），Git Bash 里：`cd "$WT" && $PY .work/diet-spec/tools/gate.py "$WT" "$WT/.work/diet-spec/gates/final" --final --shards=8`，结果看 `cat "$WT/.work/diet-spec/gates/final/gate-summary.json"`（`WT`、`PY` 同第 1 步的脚本）。
3. 一遍审查与修正：修正只按本规格改；修正若又改了生产源码，重做第 1 步，再重跑受影响的文件（`$PY .work/diet-spec/tools/gate.py "$WT" <新的输出目录> --files-from=<列表文件>`）与点名的变异（`$PY .work/diet-spec/tools/run_mutations.py <名字…>`）。测试阶段发现的、本章没有列出的现有测试因「接口约定」里的改动而失败时，在这一遍里按接口约定改它的期望，不改生产行为。

## 验收

每一条行为都有一个具名测试在函数体内断言；按裁决定下的每条规则至少登记一项源码变异，由真实行为断言杀死。人物档位一律在用例里设定（`engine_factory(root, mutate=...)` 改 `persona["tastes"]`、`edit_persona`，或直接构造人物状态与 `Tastes`），不依赖夹具人物所填的档位；期望值用口味常数与 `stocks_at` 算出，场景表里的四位小数是算好的参照值。表里写成小数的期望数额与身体数值一律用 `pytest.approx(abs=1e-9)` 断言（例如 `1.0 - 0.97` 在二进制浮点里是 0.030000000000000027；场景表仍是 `abs=1e-4`）；只有「分录 `amount` 恒等于证据 `applied`」这类两个算出值互比用 `==`。

### 提案「怎样验收」逐条对照

| 提案的验收条目 | 测试 |
| --- | --- |
| 口味规则本身：每个档位的含义表（连吃几天后腻、歇多久好、吃几回算常吃、连着几份坏才掉） | `tests/unit/life/test_taste_table.py` 的 `test_repeat_fatigue_meaning_per_level`、`test_familiar_attachment_meaning_per_level`、`test_quality_weight_properties`、`test_store_row_effects_per_level`、`test_skipping_when_fatigued_settles_into_the_stable_rhythm`、`test_daily_home_meal_is_fatigued_from_the_level_day`、`test_meals_without_quality_need_twice_the_portions`；纯函数 `tests/unit/exchange/test_taste_rules.py` |
| 口味规则本身：读取一百次与读取一次，状态和结论相同 | `tests/unit/life/test_palate_portion.py::test_stocks_at_converts_a_row_without_writing_it`、`tests/unit/life/test_palate_lists.py::test_reading_the_lists_a_hundred_times_changes_nothing`、`tests/integration/life/test_diet_repetition.py::test_observing_a_hundred_times_writes_nothing`、`tests/integration/life/test_palate_layer.py::test_observing_a_hundred_times_keeps_the_palate` |
| 口味规则本身：同一份收货重放不重复记 | `tests/integration/life/test_palate_receipts.py` 的 `test_a_delivered_order_settled_again_writes_nothing`、`test_a_restored_world_eats_the_same_portion`、`test_reopening_after_a_checkpoint_keeps_the_table_and_eats_nothing_again` |
| 三类人方向相反 | `tests/unit/life/test_taste_table.py` 的 `test_three_archetypes_eating_lunch_every_day`、`test_rotator_every_third_day_alternates_after_four_to_five_weeks`、`test_one_meal_series_sends_the_three_archetypes_opposite_ways` |
| 在地点吃的一餐：做完才记、提前结束不记、再做一遍再记一次；用了食材包的记在食材包头上，其余记在那件事头上；不出现商铺行，品质按中计 | `tests/integration/life/test_palate_meals.py` 全部用例；`tests/integration/life/test_grocery_cooking.py::test_a_kit_meal_is_eaten_under_the_kit_goods` |
| 所用的食材包：换着食材包做不出现腻，连着做同一份才出现；用家里原有的食材的那顿记在那件事头上；三种食材包句与改动前逐字相同；从检查点恢复后所用的食材包不变 | `tests/integration/life/test_grocery_cooking.py` 的 `test_rotating_kits_do_not_tire_but_the_same_kit_does`、`test_a_kit_meal_is_eaten_under_the_kit_goods`、期望值一字不改的六条现有食材包句用例、`test_the_today_entry_names_the_kit_in_the_short_form`、`test_a_branch_restored_mid_cook_uses_the_groceries_once_and_feeds_the_same`；`tests/integration/life/test_state_serialization.py::test_taste_table_and_kit_records_round_trip_through_json_with_a_byte_stable_encoding` |
| 放松需要这一笔：半句话和数额出自同一个结论，没有半句就没有这一笔；腻加 0.06、顺口减 0.05，到 1 和 0 为止；排在这一份原有的效果之后；重放不重复结算 | `tests/unit/life/test_palate_portion.py::test_relaxation_entry_amounts_and_limits`；`tests/integration/life/test_palate_receipts.py` 的 `test_the_second_of_two_portions_is_judged_after_the_first`、`test_a_tired_drink_is_relieved_before_the_palate_entry`、`test_a_tired_station_pickup_or_instant_portion_still_settles_the_entry`、`test_a_delivered_order_settled_again_writes_nothing`；`tests/integration/life/test_palate_meals.py::test_doing_it_again_writes_again_and_judges_on_the_first`；`tests/integration/life/test_diet_repetition.py::test_one_portion_flows_from_the_palate_to_the_day_digest_input`（带半句的那一份恰有一条 `palate:verdict` 分录、数额等于 `palate.applied`，不带半句的那一份没有）；`tests/integration/footprints/test_palate_export.py` |
| 隔离与不泄漏：搜索和个人助手子会话收到的全部消息与工具回执里没有胃口短语；人物收到的各层里没有存量和档位数值 | `tests/integration/runtime/test_diet_isolation.py` 的 `test_palate_phrases_never_reach_the_sub_sessions`、`test_no_stock_or_tier_code_reaches_the_persona` |
| 搜索次序：同一次搜索各页并起来恰好是全部候选、没有重复；同一次搜索重放次序相同，两次搜索次序不同；可下单的始终在前 | `tests/integration/life/test_search_order.py` 全部用例；`tests/integration/life/test_search_answer.py::test_paging_recalls_every_goods_over_hundred_and_place_filtering`；`tests/integration/runtime/test_search_session_flow.py::test_session_paging_recalls_every_goods_of_a_large_catalog`；`tests/unit/life/test_assistant_rules.py::test_assistant_goods_query_orders_candidates_by_the_ask_assistant_action` |
| 整条链路：离线跑通「吃一份 → 环境层清单 → 搜索行短语 → 收货句 → 今天条目与日回顾输入」 | `tests/integration/life/test_diet_repetition.py::test_one_portion_flows_from_the_palate_to_the_day_digest_input` |
| 真实模型：三类人设各跑 30 天 | 不在本次交付里，见「范围外」 |

### 口味规则与口味表的测试

#### 交换引擎单元测试

`tests/unit/exchange/test_constants.py` 新增 `test_taste_rule_constants_match_the_rule_table`：逐值断言上面十二个常数；两张档位表的键集合等于 `get_args(ReliefLevel)`；三张表对赋值抛 `TypeError`。

`tests/unit/exchange/test_types.py` 新增 `test_taste_feelings_and_palate_verdicts_are_closed_sets`：`get_args(TasteFeeling) == ("fatigued", "familiar")`，`get_args(PalateVerdict) == ("fatigued", "store_fatigued", "familiar")`。

新文件 `tests/unit/exchange/test_taste_rules.py`：

| 用例 | 断言 |
| --- | --- |
| `test_stocks_halve_after_one_half_life` | 经过 `36 * 3600` 秒厌倦存量恰为一半、习惯存量为 `2 ** (-36 / 504)` 倍；经过 `21 * 86400` 秒习惯存量恰为一半；经过 0 秒原样 |
| `test_a_portion_adds_coefficient_times_level_amounts` | 四档 × 系数 1 与 0.5 × 三档品质的 `fed_stocks` 等于 s + cφ、h + cαw |
| `test_habit_never_goes_below_zero` | 习惯存量 0.5、`high`、品质坏：结果 0.0；厌倦存量不受这个下限影响 |
| `test_both_lines_are_inclusive_and_fatigue_wins` | 厌倦 1.0 → `fatigued`；厌倦 0.9999、习惯 1.0 → `familiar`；厌倦 1.2、习惯 3.0 → `fatigued`；两者都不到 1 → `None` |
| `test_palate_verdict_priority` | 这样东西腻且店腻 → `fatigued`；店腻且这样东西顺口 → `store_fatigued`；这样东西顺口、店为 `None` → `familiar`；这样东西顺口、品质坏 → `None`；这样东西顺口、品质中 → `familiar`；都不成立 → `None` |
| `test_palate_relaxation_per_verdict` | `fatigued` 与 `store_fatigued` → `("source", 0.06)`；`familiar` → `("drain", 0.05)` |

新文件 `tests/unit/life/test_palate_portion.py`：直接构造一个最小 `AgentState`（编号 1、`agent:1`、身体各项取合法值、带指定的 `taste_table`）与 `Tastes(content_genres=(), food_preferences=(), media=(), repeat_fatigue=…, familiar_attachment=…)`，调用 `settle_portion` 与 `stocks_at`，不建引擎。

| 用例 | 断言 |
| --- | --- |
| `test_stocks_at_converts_a_row_without_writing_it` | 没有行时为 `TasteStocks(0.0, 0.0)`；有行时等于两条半衰期公式在 `now − last_eaten_at` 上的值；同一行同一时刻调用 100 次结果相同，行与人物的 `model_dump(mode="json")` 不变 |
| `test_the_first_portion_writes_the_item_and_the_store_at_half` | `medium`/`medium` 第一份到店品质好：证据 `None`、没有分录、身体不变；`goods[key]` 为 (1.4, 0.3, now)，`stores[store]` 为 (0.7, 0.15, now)；`contents` 不变 |
| `test_a_portion_without_a_store_writes_no_store_row_and_counts_as_medium` | `store_id` 与 `quality` 都为 `None`：`stores` 不变，习惯存量为 `α × w("中")`；已有顺口行时结论是 `familiar` |
| `test_a_content_portion_writes_only_the_content_row` | `Portion(kind="contents", …)` 只写 `contents`，`goods`、`stores` 不变 |
| `test_rows_are_converted_to_the_moment_before_adding` | 已有一行吃于 `t0`，在 `t` 再吃一份：新存量等于 `fed_stocks(stocks_at(旧行, t), …)`，`last_eaten_at == t` |
| `test_same_second_second_portion_is_judged_after_the_first` | `medium`/`none` 同一秒同款两份：第二份吃前厌倦 1.4，结论 `fatigued`、加 0.06；`low`/`none` 第二份吃前厌倦 0.75，没有结论 |
| `test_a_tired_store_gives_store_fatigued_and_adds_to_relaxation` | 商铺行厌倦存量不小于腻线、商品行为空：结论 `store_fatigued`；放松需要加 0.06，分录方向 `source` |
| `test_a_bad_portion_is_not_familiar` | 习惯存量过线、不腻：品质好得 `familiar` 与 `drain` 分录；品质坏得 `None`、没有分录 |
| `test_relaxation_entry_amounts_and_limits`（参数化） | 腻、放松需要 0.5 → 0.56，分录恰为 `{"resource": "relaxation_need", "owner": "agent:1", "direction": "source", "amount": 0.06, "cause": "palate:verdict"}`，证据 `{verdict, provided: 0.06, applied: 0.06}`；0.97 → 1.0、实得 0.03；1.0 → 1.0、实得 0.0、没有分录；店腻 0.5 → 0.56；顺口 0.5 → 0.45、`drain` 0.05；0.02 → 0.0、实得 0.02；0.0 → 0.0、实得 0.0、没有分录；没有结论 → 证据 `None`；`high`/`none` 第 1、2 天各吃一份后，第 2 天同一秒再吃第三份（吃前厌倦 3.5859）仍恰加 0.06；分录的 `amount` 恒等于证据的 `applied` |
| `test_rows_only_grow_and_a_none_none_persona_still_gets_rows` | `none`/`none` 吃一份后有行，存量 (0.0, 0.0)，`last_eaten_at == now`，结论 `None`；一年后再读行还在，映射长度不减 |
| `test_settle_portion_leaves_the_input_agent_unchanged` | 调用前后传入人物的 `model_dump(mode="json")` 相同 |

新文件 `tests/unit/life/test_taste_table.py`：场景经真实写路径 `settle_portion` 吃、经 `stocks_at` 与 `taste_feeling` 读，人物与 `Tastes` 同上。

| 用例 | 断言 |
| --- | --- |
| `test_repeat_fatigue_meaning_per_level`（按四档参数化） | 「重样厌倦度」表的每一行 |
| `test_familiar_attachment_meaning_per_level`（按四档参数化） | 「熟店依恋度」表的每一行 |
| `test_three_archetypes_eating_lunch_every_day` | 「三类人」第一张表 |
| `test_rotator_every_third_day_alternates_after_four_to_five_weeks` | 每三天一回的两个日子集合整体相等，第 28 至 58 天每个吃的那天三天依次是 `familiar`、`fatigued`、`familiar` |
| `test_one_meal_series_sends_the_three_archetypes_opposite_ways` | 「同一串进食记录」表 |
| `test_skipping_when_fatigued_settles_into_the_stable_rhythm`（按三档参数化） | 「稳定下来的节奏」表的吃的日子 |
| `test_quality_weight_properties` | 「品质权重」四条 |
| `test_store_row_effects_per_level`（按三档参数化） | 「商铺行」表 |
| `test_daily_home_meal_is_fatigued_from_the_level_day`（按三档参数化） | 「在家天天吃同一顿」表，以及每份腻着吃的应得合计 1.56、1.68、1.74 |
| `test_meals_without_quality_need_twice_the_portions` | 供餐的事那一行：`high` 第 4 份、`medium` 第 8 份才顺口 |

新文件 `tests/unit/life/test_palate_lists.py`（用 `loaded_catalog` 与直接构造的口味表；`loaded_catalog` 的夹具目录没有 `callbacks.jsonl`，`kit_goods()` 为空，所以 `test_goods_palate_priority` 的食材包两项另用 `load_catalog(grocery_environment(tmp_path / "kit") / "catalog", 7)`，`grocery_environment` 来自 `tests/life/environment_inputs.py`，登记的 `groceries` 由扑克牌重置：扑克牌 `playing-cards`（品类 `goods`，食材包）没有行时为 `untried`，商品行厌倦存量 1.4 时为 `fatigued`；同一目录里纸巾 `tissue`（品类 `goods`，不是食材包）为 None）：

| 用例 | 断言 |
| --- | --- |
| `test_an_empty_table_gives_two_empty_lists` | `palate_lists` 恰两键 `fatigued`、`familiar`，都为空 |
| `test_lists_are_ordered_by_stock_then_name` | 腻按厌倦存量降序；顺口只列不腻的行并按习惯存量降序；存量相同按名称码点序，名称也相同时按行类（商品、供餐的事、商铺）与行键 |
| `test_each_list_keeps_three_names` | 四个腻的行与四个顺口的行各只列前三个 |
| `test_each_row_kind_shows_its_catalog_name` | 商品行写商品名（含食材包），供餐的事那一行写内容标题，商铺行写地点显示名 |
| `test_a_row_leaves_the_list_when_it_decays` | 同一张表在跌出腻线前后两个时刻给出不同清单 |
| `test_reading_the_lists_a_hundred_times_changes_nothing` | 调用 100 次结果相同，口味表 `model_dump` 不变 |
| `test_goods_palate_priority` | 商品腻且店腻 → `fatigued`；店腻且商品顺口 → `store_fatigued`；只顺口 → `familiar`；没有行 → `untried`；有行但两条线都不到 → `None`；`store_id` 为空时不看店；在 `grocery_environment` 的目录上：纸巾（品类 `goods`，不是食材包）→ `None`，扑克牌（食材包）没有行 → `untried`、商品行厌倦存量 1.4 → `fatigued` |

#### 不适脉冲

`tests/unit/life/test_environment_contract_gaps.py` 新增 `test_discomfort_pulse_never_lifts_the_world_above_one`，照 `test_relief_at_interval_end_still_bills_the_preceding_actual_discomfort` 的写法构造（不适已持续三小时、已计费 1.0 小时、推进 900 秒，这一段脉冲整份是 0.025），参数化三种：

| 记录「结算后」S | 世界此刻 W | 脉冲分录 | 记录「结算后」变为 | 世界变为 |
| --- | --- | --- | --- | --- |
| 0.98 | 1.0（同一秒吃腻加了 0.02） | 没有 | 0.98 | 1.0 |
| 0.95 | 0.99（同一秒吃腻加了 0.04） | `relaxation:event` 0.01 | 0.96 | 1.0 |
| 0.95 | 0.85（同一秒饮料减了 0.10） | `relaxation:event` 0.025 | 0.975 | 0.875 |

现有 `tests/integration/life/test_body_settlement_records.py` 两个脉冲用例结果不变。

| 文件与用例 | 断言 |
| --- | --- |
| `tests/integration/life/test_state_serialization.py::test_world_state_schema_is_twenty_and_the_previous_version_is_refused` | `WORLD_SCHEMA_VERSION == 20`，`(19, 18, 17, "20", None)` 都以带 `schema_version` 的 `ValidationError` 拒绝 |
| `tests/integration/life/test_state_serialization.py::test_taste_table_and_kit_records_round_trip_through_json_with_a_byte_stable_encoding` | 人物的口味表三类行各一（存量用 `0.30000000000000004` 这类非整齐浮点）、`kit_resets` 一条、两项 `interact` 活动的 `kit` 一为商品一为家里原有的食材，经 `canonical_json` 与 `WorldState.model_validate` 往返后模型相等、第二次转储与第一次逐字节相同，经存储提交与重开后也相同 |
| `tests/integration/life/test_state_serialization.py::test_taste_table_refuses_impossible_rows` | `fatigue_stock` 为 −0.1、`habit_stock` 为 NaN、`last_eaten_at` 为 −1、行或表带未知字段，各被 `WorldState.model_validate` 拒绝 |
| `tests/unit/life/test_persisted_lifecycle_shape.py`（新用例） | `KitUse(goods_id="x", received_at=None)` 与 `KitUse(goods_id=None, received_at=1)` 以 `kit goods_id and received_at must both be set or both be null` 拒绝并写日志，同空与同不空都通过；`kit_resets` 的值没有商品以 `kit_resets entries must name the resetting goods` 拒绝；`TasteRow` 的存量为 `-0.1`、`nan`、`inf`，时刻为 `-1`，或多一个键时拒绝；`TasteTable` 多一类行时拒绝 |
| `tests/integration/life/test_constant_table_runtime.py::test_taste_rules_read_the_constant_table` | 用本文件的 `replace_constant` 换掉 `TASTE_FATIGUE_PER_PORTION`（medium 改 2.0）与 `PALATE_FATIGUE_RELAXATION`（改 0.07）后直接调用 `settle_portion`：写下的厌倦存量是 2.0，第二份的应得是 0.07；同文件「`applied` 等于分录之和」与饮料分录数额两处只取原因不是 `palate:verdict` 的分录 |
| `tests/unit/catalog/test_food_states.py::test_kit_goods_are_the_reset_goods_of_kit_states` | `kit_goods()` 恰是各食材包状态 `reset_on_goods` 的并；只被非食材包状态重置的商品不在里面 |
| `tests/unit/runtime/test_decision_round_types.py` | 世界结构号钉改 20 |

### 写入点的测试

新文件 `tests/integration/life/test_palate_receipts.py`、`tests/integration/life/test_palate_meals.py` 与 `tests/integration/life/test_grocery_cooking.py` 的新用例都经真实请求、引擎与 SQLite；表里没写档位的用例，两档都取 `medium`，这样厌倦量与习惯量都不为 0，商铺行减半和品质按中计才能被断言区分出来。

#### 新文件 `tests/integration/life/test_palate_receipts.py`

经真实请求、引擎与 SQLite，用 `tests/fixtures/dataset-environment`。驿站取件与即时到账用 `copy_environment` 加两行商品的副本：`{"app_ids": ["bilibili"], "category": "drink", "goods_id": "courier-tea", "name": "盒装冷泡茶", "price_fen": 1500}`（快递到驿站），以及 `{"app_ids": ["bilibili"], "category": "snack", "goods_id": "instant-snack", "instant": true, "name": "电子零食券", "price_fen": 800}`（即时到账）。

| 用例 | 断言 |
| --- | --- |
| `test_a_delivered_meal_writes_the_goods_and_the_selling_store_at_half` | 在家买牛肉面外卖：送到后 `goods["beef-noodles"]` 与 `stores[order.store_id]` 的存量按这一份的品质算得，商铺行是一半；事件有 `palate: null`，`resource_flows` 只有补能 |
| `test_a_store_pickup_writes_the_goods_and_the_store` | 在四季便利到店买饭团：两行都写，`last_eaten_at` 是购买完成那一秒 |
| `test_the_second_of_two_portions_is_judged_after_the_first` | 中档一次买两份牛肉面：第二条 `goods_received` 的 `palate` 为 `{"verdict": "fatigued", "provided": 0.06, "applied": a}`；`resource_flows` 依次是补能与 `palate:verdict` 的 `source`，后者数额等于 `a`；顶层 `applied` 只等于补能分录 |
| `test_a_tired_drink_is_relieved_before_the_palate_entry` | 中档一次买两份柠檬茶：第二条的分录依次是 `goods:receipt` 的 0.1 `drain` 与 `palate:verdict` 的 `source`；世界放松需要等于按这个次序各自到界为止的结果 |
| `test_a_third_different_portion_at_one_store_is_store_fatigued` | 中档在四季便利一次买饭团、薯片、柠檬茶：按事件序号前两条的 `palate` 为 null，第三条结论为 `store_fatigued` |
| `test_goods_category_writes_no_row_and_no_palate_key` | 买扑克牌：口味表不变，事件没有 `palate` 键 |
| `test_station_pickup_and_instant_write_only_the_goods_at_medium` | 副本里驿站取件盒装冷泡茶、即时到账电子零食券：各写商品一行，习惯存量为 `α·w("中")`，`stores` 不变；事件有 `palate` 键，没有 `store_id`、`quality` |
| `test_a_tired_station_pickup_or_instant_portion_still_settles_the_entry` | 中档，副本里一次驿站取件两份盒装冷泡茶；另一份引擎一次即时到账两份电子零食券。各自第二条 `goods_received` 的 `palate["verdict"] == "fatigued"`，`resource_flows[-1]` 是原因 `palate:verdict` 的 `relaxation_need` `source`、数额等于 `palate["applied"]`；下一次观察的进度层里没有这一份的 `receipt` 记录，今天条目里没有它的收货品质行，进度层与今天条目的文字里都没有「连着喝有些腻了」「连着吃有些腻了」 |
| `test_a_delivered_order_settled_again_writes_nothing` | 收货后对已提交世界再调 `settle_receipt`：`receipts == ()`，返回的世界就是原对象，口味表与身体逐值不变；对同一购买再调 `complete_purchase`、对同一订单再调 `deliver_order` 也不变 |
| `test_a_restored_world_eats_the_same_portion` | 中档先吃过一份同款，再下第二单：取送达前的已提交世界，把 `current_time` 改为这张订单的 `arrival_due_at()`，经规范 JSON 往返得到第二份世界；两份各调 `settle_receipt(…, engine.context, order_id)`，收货草稿的 `data` 逐值相同（含 `palate`），口味表 `model_dump` 相同 |
| `test_reopening_after_a_checkpoint_keeps_the_table_and_eats_nothing_again` | 收货后写检查点、重新打开存储：口味表逐值相同，`goods_received` 条数不变；继续推进不再写这一份 |
| `test_a_discomfort_pulse_in_the_second_of_a_tired_meal_stays_within_one` | 照 `test_body_settlement_records.py::hungry_at_work` 的写法让人物在公司饿着，初始放松需要取到送达那一秒 S 接近 1；中档一次点两份牛肉面，第二份腻。用例先断言前提：第二条 `palate.applied` 大于 0，且 S 加整份脉冲会超过 1。然后断言：世界放松需要不超过 1；那条身体结算记录平衡；脉冲数额等于 `min(0.10 h, 1 − S, 1 − W)`，W 是收货之后的世界值；世界等于 W 加脉冲数额 |

#### 新文件 `tests/integration/life/test_palate_meals.py`

用 `meal_environment`（「测试休息」供一餐，系列「做晚饭」只有《吃晚饭》供一餐）。

| 用例 | 断言 |
| --- | --- |
| `test_a_finished_meal_writes_the_content_row` | 做完「测试休息」：`contents["c-rest"]` 存量为 `(φ, α·w("中"))`，`last_eaten_at` 是做完那一秒；`goods`、`stores` 不变；`completion_effects` 恰四个键，`palate` 为 null |
| `test_ending_early_writes_nothing` | 做到一半收尾：口味表不变，`completion_effects` 为 null |
| `test_doing_it_again_writes_again_and_judges_on_the_first` | 中档连做两次「测试休息」：第二次 `completion_effects.palate.verdict == "fatigued"`；`resource_flows` 依次是 `energy_kcal` 补能与 `palate:verdict` 的 `source`，后者数额等于 `palate.applied` |
| `test_a_series_writes_only_its_meal_episode` | 做完三集「做晚饭」：只写 `contents["dinner-2-eat"]`；三条做完的 `activity_progress` 里只有那一集的 `completion_effects` 不为 null |
| `test_the_run_cut_off_writes_only_a_meal_finished_by_then`（参数：恰在截止那一秒做完 / 被截断） | 前者写一行，后者口味表不变 |
| `test_a_meal_never_writes_a_store_row` | 高档连做三次「测试休息」：每次做完后 `stores` 都为空，三条完成证据的结论都不是 `store_fatigued` |
| `test_reopening_after_a_checkpoint_does_not_eat_the_meal_again` | 做到一半写检查点、重新打开存储、做完：这一行只含一份的存量，带 `palate` 的完成证据只有一条 |

#### 改 `tests/integration/life/test_grocery_cooking.py`

现有的结果式与完整式用例（`test_cooking_with_the_food_at_home_names_it_in_results_and_the_day_plan`、`test_cooking_after_a_kit_arrives_names_the_kit_and_the_day_it_arrived`、`test_the_second_of_two_kits_received_before_cooking_is_the_one_used`、`test_a_state_without_reset_goods_adds_no_kit_sentence`、`test_the_kit_sentence_is_the_same_after_reopening_the_store`、`test_an_open_consumed_state_adds_only_the_kit_sentence_to_the_prompt_layers`）期望值一字不改，这就证明句子与改动前逐字相同。新增：

| 用例 | 断言 |
| --- | --- |
| `test_receiving_kits_records_the_later_one` | 收到纸巾、再收到扑克牌：`kit_resets == {"groceries": KitUse(goods_id="playing-cards", received_at=扑克牌那条 goods_received 的 occurred_at)}` |
| `test_starting_a_cook_stores_the_kit_on_the_activity` | 收到扑克牌后做饭：活动的 `kit` 等于人物的记录但不是同一个对象，开始结果快照里的 `kit` 相同；`initial=1` 从没收到过时为 `KitUse(goods_id=None, received_at=None)`；`goods=()`（不是食材包状态）与 `_plain_cook`（不凭状态）时为 None；用内容 app 时为 None |
| `test_a_kit_received_while_cooking_leaves_the_running_cook_alone` | 家里原有食材开始做饭，做饭期间外卖送来扑克牌：`kit_resets` 变了，活动的 `kit` 仍是家里原有的食材，终结结果与零点计划写「家里原有的食材」 |
| `test_a_series_keeps_its_kit_across_episodes` | `_consumed_dinner` 加收到的扑克牌：三集做完后 `kit` 不变，终结结果三行的摘要都以「用的是1月5日收到的扑克牌。」结尾 |
| `test_the_today_entry_names_the_kit_in_the_short_form` | 收到扑克牌、做饭做完并收尾：今天条目的结束行等于 `f"做饭 {起}–{止}，用1月5日收到的扑克牌"`（时刻按条目日期由 `entry_clock` 写出）；家里原有食材时以「，用家里原有的食材」结尾；`memory_search.search_memory(engine.context, 1, SearchMemoryRequest(category="全部", time="今天", keyword=None))` 的回答里有同一行 |
| `test_the_immediate_reply_to_a_cooking_start_names_the_kit` | 打开沙盒、`dispatch_world_tool` 开始做饭：`tool_message_payload["result"]["details"]["content"]["summary"] == "用买来的食材做一顿饭，吃完收拾。用的是1月5日收到的扑克牌。"` |
| `test_a_kit_meal_is_eaten_under_the_kit_goods` | 收到扑克牌后做饭做完：写 `goods["playing-cards"]`，`contents` 里没有 `cook`；`initial=1` 时写 `contents["cook"]` |
| `test_rotating_kits_do_not_tire_but_the_same_kit_does` | 中档，副本带 `_tissue_by_takeaway`、`goods=("playing-cards", "tissue")`：收扑克牌做饭、收纸巾做饭，第二次的 `palate` 为 null；另一份引擎收扑克牌做饭、再收扑克牌做饭，第二次结论为 `fatigued` |

`test_a_branch_restored_mid_cook_uses_the_groceries_once_and_feeds_the_same` 加两条断言：分支与原运行这项活动的 `kit` 相等，人物的 `kit_resets` 相等。

#### 改其余现有测试

| 文件 | 改动 |
| --- | --- |
| `tests/unit/life/test_kit_sentence.py` | 删去五条 `track_kits` 用例与对 `EMPTY_KIT_TRACK`、`KitTrack`、`track_kits` 的导入；`test_kit_phrase_has_full_and_short_forms` 改用 `worldmock.state.world.activity.KitUse(goods_id=..., received_at=...)`；新增 `test_the_event_derivation_of_the_kit_is_gone`：`settled_text` 没有 `track_kits`、`KitTrack`、`EMPTY_KIT_TRACK` 三个名字，且 `settled_text.KitUse is worldmock.state.world.activity.KitUse`（只有导入，没有自己的定义）；`entries` 没有 `activity_facts`，`agent_events` 的参数恰为 `["store", "agent_id"]`，`ActivityFacts` 的字段恰为 `("pauses", "endings", "app_progress")`，`MemoryView` 没有 `facts`；模块 docstring 改为「所用的食材包存在活动上」 |
| `tests/unit/life/test_shared_observation_contract.py` | 删去 `test_interact_sentence_requires_grocery_kit_evidence`（守卫已删） |
| `tests/unit/life/test_memory_progress_contract.py` | 签名断言改为 `["context", "store", "published"]` 与 `["context", "request", "result"]`，docstring「只收已发布界与食材包」改为「只收已发布界」；`public_result` 改为两个参数 |
| `tests/unit/life/test_result_contents.py` | 手工快照 `_interact` 加 `"kit": None`；`public_result` 改为两个参数 |
| `tests/integration/life/test_app_opening.py`、`test_autoplay_display.py`、`test_carried_records.py`、`test_content_start_evidence.py`、`test_progress_bounds.py`、`test_result_contents.py`，`tests/integration/start_interfaces/test_purchase_prefer.py`，`tests/unit/life/test_search_rules.py`（轨道 C；`test_search_activity.py`、`test_search_answer.py` 同样改，归轨道 E） | 每处 `public_result(..., {})` 去掉第三个参数 |
| `tests/unit/life/test_today_entry_events.py`、`tests/unit/memory/test_categories.py` | `agent_events(log, 1, inputs.catalog.kit_states())` 改为 `agent_events(log, 1)` |
| `tests/integration/life/test_location_meal.py` | 两处 `completion_effects` 整体相等加 `"palate": None`；`test_the_evidence_sits_on_the_finishing_progress_event` 的成员集合改为四个，docstring「恰三个成员键」改为「恰四个成员键」 |
| `tests/unit/life/test_callbacks.py` | 新增 `test_a_reset_that_is_not_a_kit_state_records_no_kit`：`fuel` 重置 `driving_days`（不是食材包状态）后 `kit_resets == {}`；`gain_on_goods` 累加后也是 `{}` |

### 人物看到什么的测试

各条都是真实行为断言；人物档位一律在用例里用 `engine_factory(mutate=...)` 或直接构造的人物状态设定。口味表用新的测试帮手 `tests/life/current_world.py::stage_taste_table(engine, table, agent_id=1)` 布置（签名与行为见「接口约定」「共用的测试帮手」），写法同 `stage_moment`：提交一份只改了这位人物 `taste_table` 的世界副本。

新文件 `tests/unit/life/test_palate_wording.py`：

| 用例 | 断言 |
| --- | --- |
| `test_row_phrases_and_half_sentences_are_exact` | 七个结果行写法与六个半句写法逐字等于「文字的唯一出处」的表（测试里写出这十三个字面量，不从生产表取）；`set(PALATE_TAILS) == set(get_args(PalateVerdict))`，`PALATE_ROW_PHRASES` 的键是它们加 `untried` |
| `test_drink_wording_replaces_eat_with_drink` | `palate_words` 只对 `drink` 换字，六个饮料写法逐字成立（字面量），`meal`、`snack`、`goods` 原样 |
| `test_schema_enums_are_the_phrase_variants` | `palate_variants(PALATE_ROW_PHRASES)` 等于 `_SEARCH_ROW` 的 `palate` 枚举，`palate_variants(PALATE_TAILS)` 等于进度层 `receipt` 记录的 `palate` 枚举 |
| `test_receipt_palate_reads_the_receipt_verdict` | `meal`、`snack`、`drink` × 三个结论与 `None` 逐一给出正确半句或 `{}`；`goods` 品类给 `{}` |
| `test_receipt_phrase_appends_the_half_sentence` | 有 `palate` 时是「店 · 商品：这份品质好，连着吃有些腻了」，没有时与改动前逐字相同 |
| `test_meal_palates_read_in_batches_equal_one_read` | 事件序列的每一个切分点分两批读与一次读完相等；跳过空结论与没有 `content` 的进度事件；保留完成先后 |

新文件 `tests/integration/life/test_palate_layer.py`：

| 用例 | 断言 |
| --- | --- |
| `test_the_environment_layer_carries_palate_after_body` | 键序是 `layer, observed_at, body, palate, location, weather, duty, tomorrow`；新人物的 `palate` 两表为空并通过 Schema |
| `test_a_tired_item_is_listed_and_leaves_after_it_decays` | 中档重样厌倦度的人在四季便利买饭团后下一次观察 `fatigued == ["饭团"]`，过 18 小时后为空 |
| `test_the_palate_is_shown_when_not_hungry` | 人物不饿（`body.appetite == "不饿"`）时 `palate` 照样出现，且与同一张口味表在饿时算出的清单相同 |
| `test_observing_a_hundred_times_keeps_the_palate` | 同一时刻 `_observation_data` 100 次，`palate` 相同，世界规范 JSON 不变 |
| `test_the_sandbox_recomputes_the_same_palate` | `sandbox_layers` 与完整观察的 `palate` 相同 |
| `test_a_palate_change_alone_does_not_wake_the_persona` | 两台只差口味表一行（这一行在推进区间内跌出腻线）的引擎推进到下一次决策时 `next_decision_at` 与 `pending_wake_reasons` 相同，`felt_bands_at_last_decision` 恰四键，而两者的 `palate` 不同 |
| `test_a_palate_change_is_delivered_whole` | 同一时刻只改口味表前后两次观察，`layer_changes` 的环境层差量恰为 `{"palate": 整份}`；口味表不变时差量里没有 `palate` |
| `test_the_assistant_environment_has_no_palate` | 个人助手首条消息的 `environment` 没有 `palate` |

新文件 `tests/integration/life/test_diet_repetition.py`：

| 用例 | 断言 |
| --- | --- |
| `test_observing_a_hundred_times_writes_nothing` | 人物 `medium`/`medium`，经真实购买收到两份同款食品后，连续 100 次 `observe_only`：每次之后已提交世界的 `model_dump(mode="json")` 与第一次之后相同，口味表逐值相同，环境层胃口成员相同 |
| `test_one_portion_flows_from_the_palate_to_the_day_digest_input` | 中档重样厌倦度、中档熟店依恋度，在四季便利：买柠檬茶 → 环境层 `fatigued == ["柠檬茶"]` → 搜索柠檬茶与饭团，`complete_searches` 后结果行依次带「刚喝过有点腻」「尚未尝过」 → 再买柠檬茶，进度层 `receipt` 记录 `palate == "连着喝有些腻了"` 且过 Schema，这条收货事件恰有一条 `palate:verdict` 分录、数额等于 `palate.applied`，而第一份没有半句、也没有这条分录 → 下一次决策的今天条目收货品质行以「，连着喝有些腻了」结尾 → 零点后 `pending_inputs(..., "day")` 的饮食行「核验」含这一行，日回顾请求的系统消息含模板新句 → 脚本化日回顾正文写入后，第二天记忆层「近三天」饮食格是这段正文 |
| `test_store_fatigue_says_this_shop` | 同店先买柠檬茶、薯片，再买饭团，饭团那一行以「，这家店连着吃有些腻了」结尾 |
| `test_familiar_needs_a_quality_that_is_not_bad` | 熟店依恋度高、重样厌倦度无，`Random.gauss` 打桩：两份「好」之后第三份「好」以「，还是吃惯的老味道」结尾，第三份「坏」没有半句 |
| `test_verified_experiences_and_the_plan_input_carry_no_half_sentence` | 同一份收货的 `experience_sentence` 与零点计划输入不含半句 |
| `test_assistant_cards_carry_the_same_phrase` | 吃过柠檬茶后一次 `ask_assistant` 引用柠檬茶与饭团，`complete_assistants` 后 `assistant_details` 的卡片依次带「刚喝过有点腻」「尚未尝过」，地点卡片没有 `palate`；完结前后口味表逐值不变；挂起恢复载荷 `resume_result_payload["assistant"]` 里的同一张卡片相同 |

`tests/integration/life/test_location_meal.py`（轨道 B）新用例：

| 用例 | 断言 |
| --- | --- |
| `test_the_same_meal_twice_in_a_day_ends_with_the_tired_half_sentence` | 中档重样厌倦度的人当天做两遍同一件供一餐的事，第二项活动的结束行以「，连着吃有些腻了」结尾、第一项没有；提前结束的那一遍没有半句 |
| `test_a_familiar_meal_ends_with_the_old_taste` | 熟店依恋度高、口味表里这件事的行习惯存量达到顺口线时（口味表用 `stage_taste_table` 布置），结束行以「，还是吃惯的老味道」结尾 |
| `test_a_series_ended_after_its_meal_episode_keeps_the_half_sentence` | 系列在中途一集供餐后再被提前结束，结束行仍带半句 |

`tests/integration/life/test_grocery_cooking.py`（轨道 B）新用例 `test_the_palate_half_sentence_follows_the_kit_segment`：重样厌倦度高的人连着两天用同一种食材包做饭（每天先收到一份扑克牌），第二天结束行是「做饭 HH:MM–HH:MM，用M月D日收到的扑克牌，连着吃有些腻了」，〈胃口段〉在〈食材段〉之后；第一天的结束行只有〈食材段〉。

新文件 `tests/integration/runtime/test_diet_isolation.py`（轨道 E）：

| 用例 | 断言 |
| --- | --- |
| `test_palate_phrases_never_reach_the_sub_sessions` | 口味表（用 `stage_taste_table` 布置）让四个结论都成立时，`SearchSessionRunner` 与 `AssistantSessionRunner` 用 `ScriptedModel` 跑完目录工具再交卷，`model.requests` 的全部消息（系统、用户、每条工具回执）不含七个结果行写法中的任何一个，也没有 `palate` 键；`project_goods_row` 的返回没有 `palate` 键；「当时查到」「当时咨询」记忆行不含结果行写法 |
| `test_no_stock_or_tier_code_reaches_the_persona` | 口味表（用 `stage_taste_table` 布置）各行存量取可辨认的值（如 1.2345678、2.3456789），渲染后的六层 user 消息里没有 `taste_table`、`fatigue_stock`、`habit_stock`、`last_eaten_at`、`store_fatigued`、`untried`，也没有这些存量的 `repr`；人设层 `tastes` 两键的值是句子而不是档位代码；环境层 `palate` 下只有字符串 |

改写（现有断言随改动变化）：

| 测试文件（轨道） | 改法 |
| --- | --- |
| `tests/unit/start_interfaces/test_system_layer_text.py`（D） | `_RULES` 加新的一条；模块与函数文档串「二十二条」改「二十三条」；条数 22 → 23、启用助手 23 → 24；`_NEW_RULE_DIGESTS` 加下标 22 的长度与摘要（按「系统层的一段话」的原文算）；整表摘要与两种 system 消息摘要改为新值（只依赖系统层，轨道内算得）；`life_prompt_sha256()`、`life_prompt_sha256(True)` 两个字面钉值不在轨道里填写（它依赖轨道 C 的 `labels.py`），由测试阶段第 1 步重算写入；新的一条不含退役词与数字 |
| `tests/integration/runtime/test_assistant_prompt_contract.py`、`tests/unit/agent_protocol/test_assistant_prompt.py`、`tests/unit/test_environment_engine_admission.py`（D） | 22 / 23 条改 23 / 24 条；`test_assistant_prompt_contract.py` 的 `life_prompt_sha256(False)` 字面钉值不在轨道里填写（它依赖轨道 C 的 `labels.py`），由测试阶段第 1 步重算写入；`test_environment_engine_admission.py` 的世界结构号钉同时改 20 |
| `tests/integration/life/test_instant_fulfillment_and_gain.py`（D） | `life_prompt_sha256()` 的字面钉值不在轨道里填写（它依赖轨道 C 的 `labels.py`），由测试阶段第 1 步重算写入 |
| `tests/integration/life/test_day_plan_arrangement.py`（C） | `_ENVIRONMENT_KEYS` 在 `body` 之后加 `palate` |
| `tests/unit/life/test_environment_layer_schema.py`（D） | 合格样本加 `palate`；补反例：缺 `palate`、`palate` 多键、清单四项、清单项不是文字、清单项为空串 |
| `tests/unit/life/test_lookup_targets_and_gate.py`（C） | 手写环境层加 `palate`；新用例 `test_layer_changes_write_the_palate_whole_only_when_it_changed`：只改 `palate` 时差量整份写出，`palate` 相同时不写 |
| `tests/unit/agents/test_day_session_and_compaction.py`（D） | 手写并经 `validate_layer` 的环境层样本加 `palate` |
| `tests/unit/profile/test_textgen.py`（D） | `Tastes(...)` 补两档；`_TAIL` 与期望卡片多「同一样东西：」一行；新用例 `test_every_tier_pair_renders_its_two_sentences`：十六种档位组合的卡片文本那一行与人设层 `tastes` 两键逐字等于提案表格的原文（测试里写出八个格子的字面量，不从 `REPEAT_FATIGUE_TEXTS`、`FAMILIAR_ATTACHMENT_TEXTS` 取），`low`/`low` 时人设层派生字段的汉字数不超过卡片文本；口味行下标不变，应对行下标加一 |
| `tests/integration/runtime/test_persona_profile.py`（D） | `persona["tastes"]` 不再等于 `card.tastes.model_dump`，改断言三数组照搬、两键是句子、键序是 `content_genres, food_preferences, media, repeat_fatigue, familiar_attachment`；长口味样本 `long_tastes` 整表替换 `tastes`，所以补 `"repeat_fatigue": "none"`、`"familiar_attachment": "none"`（否则先报缺字段），原因汉字数由 751 改 772；`test_initial_agent_state_and_profile_do_not_keep_numeric_tastes` 断言初始人物的 `taste_table` 三个映射为空、`kit_resets == {}`，世界转储里没有 `repeat_fatigue`、`familiar_attachment` 两个键；`test_new_run_makes_no_model_request_for_the_persona_and_shows_the_table_in_the_persona_layer` 的 `layer["tastes"]` 期望改为五键：三个数组照旧，另加 `"repeat_fatigue": "天天吃也不腻"`、`"familiar_attachment": "吃多少回都不算常吃的"`（夹具两档都是 `none`） |
| `tests/unit/start_interfaces/test_persona_and_memory_schemas.py`（D） | `tastes` 键序与两键枚举等于两张表的值；档位代码 `"medium"` 作值被拒 |
| `tests/unit/life/test_memory_digest_output.py`（C） | `_DAY_PROMPT` 在「不替他编没写过的感受；」之后插入「人物看到什么」「日回顾模板的一句」的原文（含「吃（喝）」三处与「这家店连着吃（喝）有些腻了」） |
| `tests/integration/life/test_search_activity.py`、`tests/integration/life/test_search_answer.py`、`tests/integration/life/test_progress_layer_schema.py`、`tests/integration/runtime/test_search_prompt_contract.py`（E）；`tests/integration/footprints/test_search_export.py`、`tests/integration/footprints/test_assistant_export.py`（F） | 整行比较的期望里，食品、零食、饮料与食材包的行多 `palate`（空口味表时是「尚未尝过」），机器行多 `palate`（空口味表时是 `"untried"`）；`test_search_activity.py`、`test_search_answer.py` 里的 `public_result(..., {})` 同时去掉第三个参数 |

### 搜索候选次序的测试

#### 新文件 `tests/integration/life/test_search_order.py`

文件文档串：「搜索候选次序：可下单的在前，同一组内按随机键 search-order:{action_id}:{goods_id} 打散；同一次搜索翻页、换筛选条件时不变，两次搜索不同，恢复与重放相同，人设、口味表与余额不进次序（docs/design/04-simulation-engine.md「出行、内容与搜索」，docs/design/08-configuration.md「唯一种子与随机键」）。」

共用的帮手（都在本文件内）：

| 帮手 | 做什么 |
| --- | --- |
| `_order_environment(tmp_path) -> Path` | `copy_environment(tmp_path / "search-order")`，往 `merchant-catalog.jsonl` 加 30 件 `{"category": "snack", "goods_id": f"order-snack-{index:02d}", "name": f"打散零食{index:02d}", "price_fen": 300 + 10 * index, "store_kinds": ["restaurant" if index % 2 else "convenience_store"]}`，按 `goods_id` 排序后用 `write_catalog_rows` 写回。单价各不相同；人在三杯咖啡时，面馆那一半可经外卖下单，便利店那一半不可下单（与 `test_progress_layer_schema.py` 的 `_answered_search` 同一前提） |
| `_at_cafe(persona, config)` | `persona["initial_location"] = "三杯咖啡"` |
| `_due_search(engine, label)` | `act(engine, label, search_world("打散零食"))`，断言 `in_progress`；`while not engine.due_searches(): advance_next(engine)`；返回唯一的 `(task, view)` |
| `_items(view, **changes)` / `_ids(view, **changes)` | 以 `{"keywords": ["打散零食"], "category": None, "app": None, "store": None, "max_price_yuan": None, "open_only": False, "limit": 50, "offset": 0}` 为底，合入 `changes` 后调 `view.search_goods`，返回 `items` 或其中的 `goods_id` 列表 |
| `_designed_order(random_state, action_id, items)` | 不调用生产帮手，直接用 `random_stream(random_state, f"search-order:{action_id}:{row['goods_id']}").random()` 作 `draw`，按 `(not row["available"], draw, row["goods_id"])` 升序，返回 `goods_id` 列表 |

| 用例 | 断言 |
| --- | --- |
| `test_orderable_goods_come_first_and_each_group_follows_the_search_order_key` | 在三杯咖啡搜「打散零食」：`task.action_id == action_identity("order")`；结果恰为 30 件 `order-snack-*`；`available` 列既有真也有假，并且真全在假之前；`goods_id` 次序等于 `_designed_order(state.random_state, task.action_id, items)`；它不等于按 `(not available, price_fen, goods_id)` 排出的旧次序 |
| `test_pages_and_filters_of_one_search_keep_every_goods_in_its_place` | 同一视图连查两次结果相同；`limit=7`、`offset` 取 0、7、14、21、28 的五页依次相接，恰等于 `limit=50` 的整表；分别加 `{"max_price_yuan": 4.5}`、`{"open_only": True}`、`{"category": "零食"}`、`{"keywords": ["打散零食0", "打散零食2"]}`、`{"store": "一心面馆"}` 再查，每次结果非空，并且等于整表按同一商品集合过滤后的子序列 |
| `test_two_searches_order_the_same_candidates_differently` | 同一环境建两个引擎（`random_state` 相同），在同一起始时刻分别以标签 `order-a`、`order-b` 搜索；两边各件候选的 `available` 完全相同；两边 `goods_id` 次序不同；各自等于用自己 `task.action_id` 算出的 `_designed_order` |
| `test_resume_and_replay_keep_the_order_of_a_running_search` | 父引擎以标签 `order` 开始搜索后，用 `branch_of(parent, tmp_path / "resume", "resume", observed["observation_event_id"])` 与 `branch_of(parent, tmp_path / "replay", "replay", ...)` 开出两个分支；重放分支的 `state.accounts["agent:1"] == BRANCH_BALANCE`，与父运行不同；三个引擎各自推进到到期，`task.action_id` 都等于 `action_identity("order")`；同一引擎连调两次 `due_searches()` 重建视图，次序相同；三个引擎的次序两两相等；`finally` 里关闭两个分支 |
| `test_persona_tastes_and_the_taste_table_stay_out_of_the_order` | 一个引擎用夹具人设，另一个引擎的人设把 `tastes.food_preferences` 改成 `["打散零食"]`、两个口味档位都改成 `high`，两者都在三杯咖啡并以同一标签 `order` 搜索，次序相同；再把第一个引擎此刻的世界深复制一份，按「口味规则与口味表」定义的口味表模型给这位人物写满口味表：30 件候选各一行，`一心面馆`、`四季便利` 各一行，厌倦存量和习惯存量都是 5.0，上次进食时刻是此刻，每行是新建的对象。用同一个 `task` 构造 `SearchCatalogView(inputs, 这份世界, task)` 查询，次序与原视图相同 |

#### `tests/unit/life/test_assistant_rules.py` 新增一条

`test_assistant_goods_query_orders_candidates_by_the_ask_assistant_action(engine_factory, tmp_path)`：

- 用 `_assistant_env(tmp_path)` 建环境，往它的目录加入与上面相同的 30 件「打散零食」。
- 引擎的 `reconsideration_interval_seconds` 设为 30，`stage_day_plan`。
- 经 `_start_assistant_suspended(engine, "order", _ask("Claude", "推荐几样零食"))` 发起咨询，取回动作身份 `aid`。
- 按同文件 `run_one_consultation` 的写法推进到 `due_assistants()` 非空：人物就绪时提交 `continue_activity`，否则 `advance_next`。
- 断言 `spec.action_id == aid`。
- 视图 `search_goods`（关键词「打散零食」，`limit=50`）恰返回 30 件，`goods_id` 次序等于用 `random_stream(state.random_state, f"search-order:{aid}:{goods_id}").random()` 按 `(not available, draw, goods_id)` 排出的次序。

#### 改写两条长尾召回测试

这两条用例今天靠「贵的商品排在第 20 名以后」成立。改写后都改成断言「各页并起来恰好是全部候选、没有重复」，与次序无关。台账里的翻页变异 `page = rows[:20]` 会让每页都是同样的 20 行，并起来的条数小于 `total`，所以两条用例都会断言失败，翻页变异仍被杀死。

| 现名 | 新名 | 改法 |
| --- | --- | --- |
| `tests/integration/life/test_search_answer.py::test_tail_recall_over_hundred_goods_and_place_filtering` | `test_paging_recalls_every_goods_over_hundred_and_place_filtering` | `_tail_catalog_environment` 的文档串改为「构造超过 100 项商品的环境副本：115 件常规饮品加一件长尾限定洛神花茶。」。用例取 `offset` 为 0、50、100（`limit=50`）的三页，拼成 `combined_ids`。删掉「前 20 行没有目标」和「目标在第 100 名之后」两条断言，改为：`pages[0]["total"] > 100`；`len(combined_ids) == len(set(combined_ids)) == pages[0]["total"]`；`{f"filler-{idx:03d}" for idx in range(1, 116)} \| {"tail-hibiscus-tea"} <= set(combined_ids)`；`pages[2]["has_more"] is False`。关键词加 `max_price_yuan=90.0` 的定点召回、`inspect_goods_offers` 与地点筛选三段原样保留。文档串改为「超过 100 项商品时按 limit 50 翻三页：各页并起来恰好是全部候选、没有重复；关键词加单价上限精准召回，地点按距离与营业筛选。断言与候选次序无关。」 |
| `tests/integration/runtime/test_search_session_flow.py::test_tail_recall_over_large_catalog_past_rank_20` | `test_session_paging_recalls_every_goods_of_a_large_catalog` | 环境构造（110 件「普通咖啡」加 `tail-special-brew`）不变。删掉 `limit 20` 第一页「没有目标」的断言。脚本模型依次发 `offset` 为 0、50、100（`limit=50`、关键词「咖啡」）的三次 `search_goods`，再交卷 `goods_ids=["tail-special-brew"]`、`place_ids=["cafe"]`、`summary="翻完三页找到目标特调咖啡。"`。三条回执取自 `model.requests[1]`、`[2]`、`[3]` 的最后一条消息，拼成 `ids`。断言：`task.turn_budget >= 11`；`len(ids) == len(set(ids)) == receipts[0]["total"]`；`{f"filler-drink-{idx:03d}" for idx in range(110)} \| {"tail-special-brew"} <= set(ids)`；`receipts[2]["has_more"] is False`；三条回执的 `remaining_turns` 依次是 `turn_budget - 1`、`- 2`、`- 3`；`out.goods_ids == ("tail-special-brew",)`；`complete_searches([out]).completed_count == 1`。文档串改为「超过 100 件商品的冻结目录中，子会话按 limit 50 翻三页：三条回执并起来恰好是全部候选、没有重复，交卷的目标通过 Fact Guard。断言与候选次序无关。」。模块文档串里的「>100 尾召回」改为「超过 100 件的翻页召回」 |

#### 次序改变后仍成立的现有用例

| 用例 | 为什么不受影响 |
| --- | --- |
| `tests/unit/life/test_search_rules.py::test_search_catalog_view_enforces_prefer_scope_offers_places_and_fact_guard` 里 `drink_by_label == drink_by_key` | 同一次搜索、等价的品类筛选，结果集合相同，次序也相同。这本身就是「同一次搜索换筛选写法次序不变」的现成证据 |
| `tests/integration/life/test_progress_layer_schema.py` 的 `_answered_search` | 用 `next(...)` 按可下单与否各挑一件，不看位置 |
| `tests/integration/footprints/test_search_export.py` 的 `_Driver._settle_searches` | 取前三件交卷；后续断言按归因规则自身复算，不写死商品 |
| `tests/integration/life/test_instant_fulfillment_and_gain.py`、`test_search_answer.py` 里即时到账的几条 | 结果只有一件 |
| 读 `goods_rows[0]` 的用例（`test_search_activity.py`、`test_search_answer.py`、`test_wakeup_roundtrip.py`、`test_search_prompt_contract.py`、`test_assistant_prompt_contract.py`） | 结果行按交卷次序排，与 `search_goods` 的次序无关 |
| 两份完整日基线 | 没有检索；随代码身份一起重新冻结（测试阶段统一做） |

### 人物声明、版本、记录与导出的测试

| 行为 | 测试文件与断言 |
| --- | --- |
| 两个档位必填、没有缺省值 | `tests/unit/test_environment_inputs.py::test_each_required_persona_field_is_rejected_when_missing_and_named`（参数来自 `REQUIRED_PERSONA_FIELDS`，新增两项）：删掉 `tastes.repeat_fatigue` 或 `tastes.familiar_attachment` 时 `rejected(...) == ("personas/persona_1.toml", "PERSONA_INVALID", "tastes.<字段> is required")` |
| 只收四档 | 同文件新用例 `test_taste_levels_outside_the_four_are_rejected_with_the_field_named`，参数化写成 `@pytest.mark.parametrize(("field", "value"), [(field, value) for field in ("repeat_fatigue", "familiar_attachment") for value in ("mid", "None", "HIGH", "", 2, True)])`，节点 id 形如 `familiar_attachment-mid`：原因恰为 `tastes.<字段>: Input should be 'none', 'low', 'medium' or 'high'`，`validate_environment` 给出同一条 `{path, code, reason}` |
| 四档都能加载、照写保留 | 同文件新用例 `test_each_taste_level_loads_and_is_kept_as_written`，两个字段 × 四档：`parse_persona_file(...)[0].tastes.<字段> == 档位`，`persona_card(loaded).tastes` 里也是这个档位名 |
| 人物声明结构号 4 | 同文件 `test_old_schema_versions_are_rejected_without_an_old_format_reader` 参数改 `[1, 2, 3]`、原因 `schema_version: Input should be 4`；`test_values_exactly_at_a_length_or_count_limit_load` 断言 `schema_version == 4` |
| 命令行 `validate` 写出同样的原因 | `tests/system/environment/test_validation.py::test_persona_table_failures_are_reported_with_the_field_named` 的参数改为 `(b"schema_version = 4\n", b"schema_version = 3\n", "schema_version: Input should be 4")`，并新增 `(b'repeat_fatigue = "none"\n', b"", "tastes.repeat_fatigue is required")` 与 `(b'familiar_attachment = "none"\n', b'familiar_attachment = "often"\n', "tastes.familiar_attachment: Input should be 'none', 'low', 'medium' or 'high'")` |
| 档位那一行计入 600 汉字 | `tests/unit/test_environment_inputs.py::test_card_text_over_600_hanzi_is_rejected_at_load_although_every_field_is_within_its_limit`：卡片多出 21 个汉字（夹具两档都是 `none`），`_crowded(document, 4)` 恰 600 汉字可以加载，`_crowded(document, 5)` 以 `persona card render exceeds budget: 601 hanzi > 600 (input-side problem, not truncated)` 拒绝；`tests/integration/runtime/test_persona_profile.py` 的长口味用例原因改 772 |
| 四档类型只有一个家 | `tests/unit/engineering/test_single_source.py`（`OWNERS` 新登记）；`tests/unit/engineering/test_import_graph.py` 照旧通过（基础模块只导入基础模块） |
| 胃口结论形状 | 新文件 `tests/unit/footprints/test_palate_evidence.py`：`valid_palate` 对 null、三种结论、`applied` 为 0、`applied` 等于 `provided` 为真；对多键、少键、结论为 `untried` 或 null、`store_sold` 为假时的 `store_fatigued`、`provided` 为布尔或 0、`applied` 大于 `provided` 或为负、`nan`、`inf`、数写成字符串、不是对象，逐项为假 |
| 收货行沿用事件的结论 | `tests/unit/footprints/test_purchases.py` 新用例 `test_food_receipt_rows_carry_the_palate_of_their_source`：`engine_factory(mutate=...)` 先做 `tests/footprints/recording.py` 的 `short_window`（开局在四季便利、运行一小时），再把档位设为 `repeat_fatigue = "medium"`、`familiar_attachment = "none"`，一次买两份柠檬茶和一份纸巾并做完这次购买；`project_purchase_facts` 的两条柠檬茶收货行带各自事件的 `palate`（第一份 null，第二份 `fatigued`），纸巾收货行没有 `palate` 键 |
| 收货认证 | `tests/integration/footprints/test_acs_invariants.py` 新用例 `test_receipt_export_authenticates_the_palate_of_each_food_receipt`，参数 `corruption` 取四个值，在 `real_export` 的事实上篡改：`row_differs` 把柠檬茶收货行的 `palate` 换成与事件不同的合法对象；`both_dropped` 把柠檬茶的事件与行都删掉 `palate`；`goods_carries_palate` 给纸巾的事件与行都加 `palate: null`；`bad_shape` 把柠檬茶的事件与行同写成只有 `verdict` 的对象；每种都以 `Goods receipt palate disagrees with its order or source` 拒绝；未篡改的事实照旧通过 |
| 这家店腻了只在有店时 | 新文件 `tests/unit/footprints/test_receipt_palate.py`（导入 `_receipt_palate`，同 `test_environment_contract.py` 导入 `_payment_invariants` 的写法），用例 `test_store_fatigue_only_on_receipts_sold_by_a_store` 用一个 `@pytest.mark.parametrize("fulfillment,verdict", [(f, v) for f in ("pickup", "delivery", "station_pickup", "instant") for v in ("fatigued", "store_fatigued", "familiar", None)])`（节点 id 形如 `instant-store_fatigued`）参数化四种履约 × 三种结论与 null，构造一张饮料订单、一条带该结论的收货事件与相同的收货行；`store_fatigued` 在 `station_pickup`、`instant` 上以 `Goods receipt palate disagrees with its order or source` 拒绝，在 `pickup`、`delivery` 上通过，其余组合都通过 |
| 完成效果合同四个成员 | `tests/unit/footprints/test_app_usage.py`：`_EFFECTS`、`_SOCIAL_ONLY` 补 `"palate": None`；通过的参数加「补能且胃口为 `fatigued`」；拒绝的参数加 `palate-key-missing`（只剩三个成员）、`palate-without-food`、`palate-store-fatigued`、`palate-extra-key`、`palate-applied-above-provided`，全部以 `Activity completion effects must use the current location completion contract` 拒绝；文档串的「三个成员」改为四个 |
| 真实导出带结论并通过认证 | 新文件 `tests/integration/footprints/test_palate_export.py`。收货一侧：`short_window` 加设档 `repeat_fatigue = "medium"`、`familiar_attachment = "none"`，在四季便利一次买两份柠檬茶，运行到截止并导出；第一份 `goods_received.data["palate"] is None`、`resource_flows` 里没有 `palate:verdict`；第二份 `palate == {"verdict": "fatigued", "provided": 0.06, "applied": 0.06}`，`resource_flows[-1]` 是 `relaxation_need` 的 `source`、数额 0.06、原因 `palate:verdict`，顶层 `applied` 等于原因为 `goods:receipt` 的分录数额之和；导出的两条收货行带同样的 `palate`，`verified-experiences.jsonl` 的 `received` 行没有 `palate`；`validate_export` 通过（身体结算认证照常通过）。做完供餐的事一侧：在 `meal_environment` 里同样设档，把供一餐的「测试休息」连做两遍并导出；第二遍那条 `activity_progress` 的 `completion_effects["palate"]["verdict"] == "fatigued"`，`resource_flows` 里原因为 `palate:verdict` 的那条恰在完成效果成员的分录之后、在其余分录之前，数额等于 `palate.applied`；第一遍的 `palate` 为 null、没有这条分录；`validate_export` 通过 |
| 导出结构号 12 | `tests/integration/footprints/test_acs_export.py::test_actual_purchase_content_and_current_artifacts_are_authenticated`：`manifest["schema_version"] == 12`、检查点世界 20，活动行都有 `kit` 键；其余导出测试的钉见上文 |
| 整日基线与查看器样例是当前宿主录出的 | `tests/system/lifecycle/test_complete_day_baseline.py`（两种整日与冻结基线逐键相等，规则版本 9）、`tests/system/lifecycle/test_run_viewer_recording.py`、`tests/system/viewer/test_run_viewer.py` |
| 不新增事件种类与唤醒原因 | `tests/integration/footprints/test_event_fields.py` 的冻结闭集不改即通过 |

### 设计文档的测试

| 行为 | 测试 |
| --- | --- |
| 设计正文与手册里新增和改写的链接、锚点都能解析 | `tests/unit/engineering/test_documentation_gate.py`（运行 `scripts/documentation_gate.py` 的同一检查） |
| 设计说明书能从改后的正文生成 | `tests/unit/engineering/test_design_doc_build.py` |
| 02 参数表的每个数值就是代码里的规则常数（两个半衰期 129600 秒与 1814400 秒、四档 `φ` 与 `α`、品质权重、商铺系数 0.5、两条线 1、0.06 与 0.05），规则版本是 9 | `tests/unit/exchange/test_constants.py` |
| 06 两个口味档位表的八个格子就是人设层两键与卡片文本那一行的写法，十六种组合逐字相同，卡片行格式是「同一样东西：……。……。」 | `tests/unit/profile/test_textgen.py`、`tests/integration/runtime/test_persona_profile.py` |
| 06「提示与工具」表里的 23 条与 24 条 | `tests/unit/start_interfaces/test_system_layer_text.py` |
| 08 人物声明 v4、缺档位与写错档位的拒绝原因 | `tests/unit/test_environment_inputs.py` |
| 09 世界版本 20 与新字段往返 | `tests/integration/life/test_state_serialization.py` |
| 05 导出版本 12 | `tests/integration/footprints/test_acs_export.py` |
| 03 规则版本 9 与手册里的清单写法 | `tests/unit/catalog/test_manifest_version.py` |

### 测试文件清单

新增：

| 目录 | 文件（轨道） |
| --- | --- |
| `tests/unit/exchange/` | `test_taste_rules.py`（A） |
| `tests/unit/life/` | `test_palate_portion.py`（A）、`test_taste_table.py`（A）、`test_palate_lists.py`（A）、`test_palate_wording.py`（C） |
| `tests/unit/footprints/` | `test_palate_evidence.py`（F）、`test_receipt_palate.py`（F） |
| `tests/integration/life/` | `test_palate_receipts.py`（B）、`test_palate_meals.py`（B）、`test_palate_layer.py`（C）、`test_diet_repetition.py`（C）、`test_search_order.py`（E） |
| `tests/integration/runtime/` | `test_diet_isolation.py`（E） |
| `tests/integration/footprints/` | `test_palate_export.py`（F） |

改动（括号里是轨道）：

| 目录 | 文件 |
| --- | --- |
| `tests/` | `dataset_acceptance.py`（G） |
| `tests/life/` | `current_world.py`（C）、`persona_inputs.py`（D） |
| `tests/unit/` | `test_environment_inputs.py`（D）、`test_input_warnings.py`（D）、`test_environment_engine_admission.py`（D） |
| `tests/unit/exchange/` | `test_constants.py`（A）、`test_types.py`（A） |
| `tests/unit/catalog/` | `test_food_states.py`（A）、`test_manifest_version.py`（F）、`test_identity.py`（F）、`test_loader.py`（F）、`test_dataset_negative_contract.py`（F） |
| `tests/unit/life/` | `test_environment_contract_gaps.py`（A）、`test_persisted_lifecycle_shape.py`（A）、`test_callbacks.py`（B）、`test_kit_sentence.py`（C）、`test_shared_observation_contract.py`（C）、`test_memory_progress_contract.py`（C）、`test_result_contents.py`（C）、`test_search_rules.py`（C）、`test_today_entry_events.py`（C）、`test_lookup_targets_and_gate.py`（C）、`test_memory_digest_output.py`（C）、`test_environment_layer_schema.py`（D）、`test_assistant_rules.py`（E） |
| `tests/unit/memory/` | `test_categories.py`（C） |
| `tests/unit/profile/` | `test_textgen.py`（D） |
| `tests/unit/start_interfaces/` | `test_persona_and_memory_schemas.py`（D）、`test_system_layer_text.py`（D） |
| `tests/unit/agent_protocol/` | `test_assistant_prompt.py`（D） |
| `tests/unit/agents/` | `test_day_session_and_compaction.py`（D） |
| `tests/unit/runtime/` | `test_decision_round_types.py`（A） |
| `tests/unit/footprints/` | `test_app_usage.py`（F）、`test_purchases.py`（F）、`test_branch_coverage.py`（F） |
| `tests/unit/engineering/` | `test_single_source.py`（G）、`test_freeze_rrs_baseline.py`（F） |
| `tests/integration/life/` | `test_state_serialization.py`（A）、`test_constant_table_runtime.py`（A）、`test_grocery_cooking.py`（B）、`test_location_meal.py`（B）、`test_result_contents.py`（C）、`test_app_opening.py`（C）、`test_autoplay_display.py`（C）、`test_carried_records.py`（C）、`test_content_start_evidence.py`（C）、`test_progress_bounds.py`（C）、`test_day_plan_arrangement.py`（C）、`test_instant_fulfillment_and_gain.py`（D）、`test_search_answer.py`（E）、`test_search_activity.py`（E）、`test_progress_layer_schema.py`（E） |
| `tests/integration/start_interfaces/` | `test_purchase_prefer.py`（C） |
| `tests/integration/runtime/` | `test_persona_profile.py`（D）、`test_assistant_prompt_contract.py`（D）、`test_search_session_flow.py`（E）、`test_search_prompt_contract.py`（E）、`test_environment_identity.py`（F） |
| `tests/integration/footprints/` | `test_acs_invariants.py`、`test_acs_export.py`、`test_assistant_export.py`、`test_autoplay_export.py`、`test_phone_record_export.py`、`test_search_export.py`（均为 F） |
| `tests/system/environment/` | `test_validation.py`（F） |
| `tests/system/lifecycle/` | `test_run_manifest.py`、`test_complete_day_baseline.py`、`test_complete_day_scripts.py`（均为 F） |
| `tests/fixtures/` | 三份人物 TOML 与两份目录清单（F）；`dayrun-activity-baseline.json`、`dayrun-callback-baseline.json`、`viewer-context.json`（测试阶段） |

### 单一归宿登记

`tests/unit/engineering/test_single_source.py` 的 `OWNERS` 追加（已有条目的文件在原元组末尾追加；标「OWNERS 新条目」的文件在 `OWNERS` 里新起一条，其中只有标「新文件」的两个是新建的源文件，其余都是已有文件）：

| 文件 | 追加的名字 |
| --- | --- |
| `src/worldmock/exchange_engine/definitions/constants.py` | `TASTE_FATIGUE_HALF_LIFE_SECONDS`、`TASTE_HABIT_HALF_LIFE_SECONDS`、`TASTE_FATIGUE_PER_PORTION`、`TASTE_HABIT_PER_PORTION`、`TASTE_QUALITY_WEIGHTS`、`TASTE_UNRATED_QUALITY`、`TASTE_ITEM_COEFFICIENT`、`TASTE_STORE_COEFFICIENT`、`TASTE_FATIGUE_LINE`、`TASTE_FAMILIAR_LINE`、`PALATE_FATIGUE_RELAXATION`、`PALATE_FAMILIAR_RELAXATION` |
| `src/worldmock/exchange_engine/definitions/types.py` | `ReliefLevel`、`FOOD_GOODS_CATEGORIES`、`TasteFeeling`、`PalateVerdict` |
| `src/worldmock/exchange_engine/commerce/taste.py`（新文件，OWNERS 新条目） | `TasteStocks`、`decayed_stocks`、`fed_stocks`、`taste_feeling`、`palate_verdict`、`palate_relaxation` |
| `src/worldmock/simulation_engine/body/palate.py`（新文件，OWNERS 新条目） | `PALATE_CAUSE`、`Portion`、`stocks_at`、`settle_portion`、`palate_lists`、`goods_palate` |
| `src/worldmock/state/world/agent.py` | `TasteRow`、`TasteTable` |
| `src/worldmock/state/world/activity.py`（OWNERS 新条目） | `KitUse` |
| `src/worldmock/state/observation/labels.py` | `PALATE_ROW_PHRASES`、`PALATE_TAILS`、`PALATE_LIST_LIMIT`、`palate_words`、`palate_variants` |
| `src/worldmock/configuration/persona/persona_text.py`（OWNERS 新条目） | `REPEAT_FATIGUE_TEXTS`、`FAMILIAR_ATTACHMENT_TEXTS` |
| `src/worldmock/simulation_engine/observation/wording/settled_text.py`（OWNERS 新条目） | `receipt_palate`、`meal_palates` |
| `src/worldmock/simulation_engine/activities/search/search_activity.py`（OWNERS 新条目） | `answer_goods_rows` |
| `src/worldmock/recording_engine/events/models.py`（OWNERS 新条目） | `valid_palate` |

`test_import_graph.py` 不改：新代码没有函数内导入，基础模块（`types.py`、`constants.py`、`state/**`、`configuration/inputs/models.py`）只导入基础模块。

### 源码变异台账

登记在 [`tests/dataset_acceptance.py`](../../../tests/dataset_acceptance.py)。每项的原文在所属符号的源码行范围内恰出现一次，替换后能编译；杀手都是函数体内以断言、`KeyError`、`ValueError` 或 `ValidationError` 失败、180 秒内跑完的测试节点，没有 skip 或 xfail。符号写法同现有条目（`模块::限定名`，类方法写 `Class.method`，模块级常量写常量名）；参数化杀手的节点后缀以本表为准，相应测试按上文写定的参数化（参数次序、参数名与 `pytest.param` 的 `id`）生成这些 id。

改写与退役的现有条目：

| 条目 | 改法 |
| --- | --- |
| `rules_version_still_five` | 原文 `RULES_VERSION = 9`，替换 `RULES_VERSION = 8`；杀手不变 |
| `world_schema_version_still_fifteen` | 原文 `WORLD_SCHEMA_VERSION = 20`，替换 `WORLD_SCHEMA_VERSION = 19`；杀手不变 |
| `export_schema_version_still_seven` | 原文 `EXPORT_SCHEMA_VERSION = 12`，替换 `EXPORT_SCHEMA_VERSION = 11`；杀手不变 |
| `kit_sentence_left_out` | 原文 `sentence += "，" + kit_phrase(activity.kit, context.catalog, zone, False)`，替换 `pass`；杀手不变 |
| `terminal_result_lists_no_contents` | 原文 `details.update(_done_contents(_activity_rows(payload), inputs))`，替换 `pass`；杀手不变 |
| `observation_passes_no_published_bound` | 原文 `view = progress_layer.progress_view(layer, self.context.store, memory.published)`，替换 `view = progress_layer.progress_view(layer, self.context.store, 0)`；杀手不变 |
| `search_goods_ignores_offset_pagination` | 符号、原文与替换不变；杀手改为 `tests/integration/life/test_search_answer.py::test_paging_recalls_every_goods_over_hundred_and_place_filtering` 与 `tests/integration/runtime/test_search_session_flow.py::test_session_paging_recalls_every_goods_of_a_large_catalog` |
| `kit_from_the_earliest_reset` | 退役：它的符号 `settled_text::track_kits` 已删除；同一条规则由下表的 `kit_reset_keeps_the_earliest_receipt` 守 |

台账里其余锚在改动模块里的条目原文都不动：`completion_effects_not_settled_when_completed`、`completion_effects_settled_before_the_content_finishes`（`settle_completion` 的两个提前返回）、`start_does_not_consume_the_state`、`resume_consumes_the_state_again`、`consume_on_start_skips_decrement`、`gain_on_receipt_not_clamped_to_cap`、`food_receipt_applied_by_subtraction`、`content_relaxation_ignored`、`content_social_ignored`、`natural_growth_doubled`、`instant_export_allows_forged_quality`、`rhythm_discomfort_pulse_skipped`。

新增条目：

| 名称 | 符号 | 原文 → 替换 | 杀手 |
| --- | --- | --- | --- |
| `taste_fatigue_half_life_one_day` | `worldmock.exchange_engine.definitions.constants::TASTE_FATIGUE_HALF_LIFE_SECONDS` | `TASTE_FATIGUE_HALF_LIFE_SECONDS = 36 * 3600` → `TASTE_FATIGUE_HALF_LIFE_SECONDS = 24 * 3600` | `tests/unit/life/test_taste_table.py::test_repeat_fatigue_meaning_per_level` |
| `taste_habit_half_life_two_weeks` | `…constants::TASTE_HABIT_HALF_LIFE_SECONDS` | `TASTE_HABIT_HALF_LIFE_SECONDS = 21 * 86400` → `TASTE_HABIT_HALF_LIFE_SECONDS = 14 * 86400` | `tests/unit/life/test_taste_table.py::test_familiar_attachment_meaning_per_level` |
| `fatigue_per_portion_medium_as_low` | `…constants::TASTE_FATIGUE_PER_PORTION` | `"medium": 1.4` → `"medium": 0.75` | `tests/unit/life/test_taste_table.py::test_repeat_fatigue_meaning_per_level` |
| `habit_per_portion_high_as_medium` | `…constants::TASTE_HABIT_PER_PORTION` | `"high": 0.6` → `"high": 0.3` | `tests/unit/life/test_taste_table.py::test_familiar_attachment_meaning_per_level` |
| `bad_quality_weight_as_medium` | `…constants::TASTE_QUALITY_WEIGHTS` | `"坏": -2.0` → `"坏": 0.5` | `tests/unit/life/test_taste_table.py::test_quality_weight_properties` |
| `unrated_quality_counted_as_good` | `…constants::TASTE_UNRATED_QUALITY` | `TASTE_UNRATED_QUALITY = "中"` → `TASTE_UNRATED_QUALITY = "好"` | `tests/unit/life/test_taste_table.py::test_meals_without_quality_need_twice_the_portions` |
| `store_row_counted_in_full` | `…constants::TASTE_STORE_COEFFICIENT` | `TASTE_STORE_COEFFICIENT = 0.5` → `TASTE_STORE_COEFFICIENT = 1.0` | `tests/unit/life/test_taste_table.py::test_store_row_effects_per_level`、`tests/unit/life/test_palate_portion.py::test_the_first_portion_writes_the_item_and_the_store_at_half` |
| `fatigue_relaxation_as_familiar_amount` | `…constants::PALATE_FATIGUE_RELAXATION` | `PALATE_FATIGUE_RELAXATION = 0.06` → `PALATE_FATIGUE_RELAXATION = 0.05` | `tests/unit/life/test_palate_portion.py::test_relaxation_entry_amounts_and_limits` |
| `familiar_wins_over_fatigued` | `worldmock.exchange_engine.commerce.taste::taste_feeling` | `if stocks.fatigue >= TASTE_FATIGUE_LINE:` → `if stocks.fatigue >= TASTE_FATIGUE_LINE and stocks.habit < TASTE_FAMILIAR_LINE:` | `tests/unit/exchange/test_taste_rules.py::test_both_lines_are_inclusive_and_fatigue_wins` |
| `store_fatigue_judged_before_item` | `…taste::palate_verdict` | `if feeling == "fatigued":` → `if feeling == "fatigued" and (store is None or taste_feeling(store) != "fatigued"):` | `tests/unit/exchange/test_taste_rules.py::test_palate_verdict_priority` |
| `bad_portion_still_familiar` | `…taste::palate_verdict` | `if feeling == "familiar" and quality != "坏":` → `if feeling == "familiar":` | `tests/unit/exchange/test_taste_rules.py::test_palate_verdict_priority` |
| `habit_not_floored_at_zero` | `…taste::fed_stocks` | `max(0.0, stocks.habit + coefficient * TASTE_HABIT_PER_PORTION[familiar_attachment]` → `(stocks.habit + coefficient * TASTE_HABIT_PER_PORTION[familiar_attachment]` | `tests/unit/exchange/test_taste_rules.py::test_habit_never_goes_below_zero` |
| `familiar_relaxation_raises_the_need` | `…taste::palate_relaxation` | `return DRAIN_DIRECTION, PALATE_FAMILIAR_RELAXATION` → `return SOURCE_DIRECTION, PALATE_FAMILIAR_RELAXATION` | `tests/unit/exchange/test_taste_rules.py::test_palate_relaxation_per_verdict` |
| `discomfort_pulse_ignores_the_world_value` | `worldmock.simulation_engine.scheduling.clock.rhythm::_apply_discomfort_pulse` | `base = max(after["relaxation_need"], agent.body.relaxation_need)` → `base = after["relaxation_need"]` | `tests/unit/life/test_environment_contract_gaps.py::test_discomfort_pulse_never_lifts_the_world_above_one`、`tests/integration/life/test_palate_receipts.py::test_a_discomfort_pulse_in_the_second_of_a_tired_meal_stays_within_one` |
| `palate_entry_not_recorded` | `worldmock.simulation_engine.body.palate::_settle_relaxation` | `return changed, evidence, [flow]` → `return changed, evidence, []` | `tests/unit/life/test_palate_portion.py::test_relaxation_entry_amounts_and_limits`、`tests/integration/life/test_palate_receipts.py::test_the_second_of_two_portions_is_judged_after_the_first`、`tests/integration/life/test_palate_meals.py::test_doing_it_again_writes_again_and_judges_on_the_first` |
| `palate_list_uncapped` | `…palate::_ranked` | `return [row.name for row in ordered[:PALATE_LIST_LIMIT]]` → `return [row.name for row in ordered]` | `tests/unit/life/test_palate_lists.py::test_each_list_keeps_three_names` |
| `store_fatigue_after_familiar` | `…palate::goods_palate` | `if store_id is not None and taste_feeling(stocks_at(table.stores.get(store_id), now)) == "fatigued":` → `if store_id is not None and taste_feeling(stocks_at(table.stores.get(store_id), now)) == "fatigued" and feeling != "familiar":` | `tests/unit/life/test_palate_lists.py::test_goods_palate_priority` |
| `kit_goods_not_judged` | `…palate::goods_palate` | `if row["category"] not in FOOD_GOODS_CATEGORIES and goods_id not in catalog.kit_goods():` → `if row["category"] not in FOOD_GOODS_CATEGORIES:` | `tests/unit/life/test_palate_lists.py::test_goods_palate_priority` |
| `kit_reset_keeps_the_earliest_receipt` | `worldmock.simulation_engine.scheduling.callbacks.callbacks::_record_kit` | `{**agent.kit_resets, name: kit}` → `{name: kit, **agent.kit_resets}` | `tests/integration/life/test_grocery_cooking.py::test_the_second_of_two_kits_received_before_cooking_is_the_one_used`、`tests/integration/life/test_grocery_cooking.py::test_receiving_kits_records_the_later_one` |
| `kit_recorded_for_any_reset_state` | `…callbacks::_record_kit` | `if name not in kits:` → `if False:` | `tests/unit/life/test_callbacks.py::test_a_reset_that_is_not_a_kit_state_records_no_kit` |
| `cooking_ignores_the_received_kit` | `worldmock.simulation_engine.activities.content.interact::_use_kit` | `kit = KitUse(goods_id=None, received_at=None) if record is None else record.model_copy()` → `kit = KitUse(goods_id=None, received_at=None)` | `tests/integration/life/test_grocery_cooking.py::test_cooking_after_a_kit_arrives_names_the_kit_and_the_day_it_arrived` |
| `kit_copied_for_any_consumed_state` | `…interact::InteractivityRuntime._consume` | `if content.consumes_state in self.context.catalog.kit_states():` → `if True:` | `tests/integration/life/test_grocery_cooking.py::test_a_state_without_reset_goods_adds_no_kit_sentence` |
| `meal_not_eaten` | `…interact::InteractivityRuntime.settle_completion` | `if effects.food is not None:` → `if False:` | `tests/integration/life/test_palate_meals.py::test_a_finished_meal_writes_the_content_row` |
| `kit_meal_eaten_under_the_content` | `…interact::_meal_portion` | `if kit is not None and kit.goods_id is not None:` → `if False:` | `tests/integration/life/test_grocery_cooking.py::test_a_kit_meal_is_eaten_under_the_kit_goods`、`tests/integration/life/test_grocery_cooking.py::test_rotating_kits_do_not_tire_but_the_same_kit_does` |
| `meal_counts_as_good_quality` | `…interact::_meal_portion` | `return Portion(kind="contents", key=content_id, store_id=None, quality=None)` → `return Portion(kind="contents", key=content_id, store_id=None, quality="好")` | `tests/integration/life/test_palate_meals.py::test_a_finished_meal_writes_the_content_row` |
| `drinks_not_eaten` | `worldmock.exchange_engine.definitions.types::FOOD_GOODS_CATEGORIES` | `FOOD_GOODS_CATEGORIES = frozenset({"meal", "snack", "drink"})` → `FOOD_GOODS_CATEGORIES = frozenset({"meal", "snack"})` | `tests/integration/life/test_palate_receipts.py::test_a_tired_drink_is_relieved_before_the_palate_entry` |
| `receipt_eats_goods_too` | `worldmock.simulation_engine.commerce.fulfillment.receipt::settle_receipt` | `if order.category in FOOD_GOODS_CATEGORIES:` → `if True:` | `tests/integration/life/test_palate_receipts.py::test_goods_category_writes_no_row_and_no_palate_key` |
| `receipt_store_row_dropped` | `…receipt::_eat_portion` | `store_id=order.store_id` → `store_id=None` | `tests/integration/life/test_palate_receipts.py::test_a_delivered_meal_writes_the_goods_and_the_selling_store_at_half` |
| `palate_shown_only_when_hungry` | `worldmock.simulation_engine.observation.layers.environment_layer::environment_layer` | `"palate": palate_lists(context.agent, context.catalog, context.state.current_time),` → `**({} if levels["appetite"] == "不饿" else {"palate": palate_lists(context.agent, context.catalog, context.state.current_time)}),` | `tests/integration/life/test_palate_layer.py::test_the_palate_is_shown_when_not_hungry` |
| `palate_changes_not_delivered` | `worldmock.simulation_engine.observation.layers.observe::_environment_changes` | `("observed_at", "body", "palate", "location", "weather", "duty", "tomorrow")` → `("observed_at", "body", "location", "weather", "duty", "tomorrow")` | `tests/integration/life/test_palate_layer.py::test_a_palate_change_is_delivered_whole`、`tests/unit/life/test_lookup_targets_and_gate.py::test_layer_changes_write_the_palate_whole_only_when_it_changed` |
| `receipt_tail_dropped` | `worldmock.simulation_engine.observation.wording.settled_text::receipt_phrase` | `tail = f"，{fields['palate']}" if "palate" in fields else ""` → `tail = ""` | `tests/integration/life/test_diet_repetition.py::test_one_portion_flows_from_the_palate_to_the_day_digest_input`、`tests/unit/life/test_palate_wording.py::test_receipt_phrase_appends_the_half_sentence` |
| `meal_tail_dropped` | `worldmock.simulation_engine.observation.memory.entries::_meal_tail` | `return "".join(f"，{PALATE_TAILS[verdict]}" for verdict in verdicts)` → `return ""` | `tests/integration/life/test_location_meal.py::test_the_same_meal_twice_in_a_day_ends_with_the_tired_half_sentence` |
| `drink_keeps_eat_wording` | `worldmock.state.observation.labels::palate_words` | `return text.replace("吃", "喝") if category == "drink" else text` → `return text` | `tests/unit/life/test_palate_wording.py::test_drink_wording_replaces_eat_with_drink` |
| `persona_fatigue_sentence_swapped` | `worldmock.configuration.persona.persona_text::REPEAT_FATIGUE_TEXTS` | `"medium": "吃完当天晚上不想再吃同款；连吃两天，第三天还腻，歇一天就好",` → `"medium": "天天吃也不腻",` | `tests/unit/profile/test_textgen.py::test_every_tier_pair_renders_its_two_sentences` |
| `previous_persona_version_accepted` | `worldmock.configuration.inputs.models::PersonaConfig` | `schema_version: Literal[4]` → `schema_version: Literal[3, 4]` | `tests/unit/test_environment_inputs.py::test_old_schema_versions_are_rejected_without_an_old_format_reader[3]` |
| `taste_level_gets_a_default` | `worldmock.configuration.inputs.models::Tastes` | `repeat_fatigue: ReliefLevel` → `repeat_fatigue: ReliefLevel = "none"` | `tests/unit/test_environment_inputs.py::test_each_required_persona_field_is_rejected_when_missing_and_named[tastes.repeat_fatigue]` |
| `taste_level_accepts_any_word` | `worldmock.configuration.inputs.models::Tastes` | `familiar_attachment: ReliefLevel` → `familiar_attachment: str` | `tests/unit/test_environment_inputs.py::test_taste_levels_outside_the_four_are_rejected_with_the_field_named[familiar_attachment-mid]` |
| `search_order_sorts_by_unit_price` | `worldmock.simulation_engine.activities.search.search_catalog::_matching_goods_rows` | `draw = _search_order_draw(state.random_state, task.action_id, goods_id)` → `draw = row["price_fen"]` | `tests/integration/life/test_search_order.py::test_orderable_goods_come_first_and_each_group_follows_the_search_order_key` |
| `unorderable_goods_mixed_into_the_order` | `…search_catalog::_matching_goods_rows` | `rows.append(((not row["available"], draw, goods_id), row))` → `rows.append(((False, draw, goods_id), row))` | `tests/integration/life/test_search_order.py::test_orderable_goods_come_first_and_each_group_follows_the_search_order_key` |
| `search_order_ignores_the_search` | `…search_catalog::_search_order_draw` | `f"search-order:{action_id}:{goods_id}"` → `f"search-order:{goods_id}"` | `tests/integration/life/test_search_order.py::test_two_searches_order_the_same_candidates_differently` |
| `assistant_search_order_keyed_by_the_activity` | `worldmock.simulation_engine.activities.assistant.assistant_context::_catalog_spec_for_assistant` | `action_id=task.action_id,` → `action_id=task.activity_id,` | `tests/unit/life/test_assistant_rules.py::test_assistant_goods_query_orders_candidates_by_the_ask_assistant_action` |
| `answer_rows_without_palate` | `worldmock.simulation_engine.activities.search.search_activity::answer_goods_rows` | `return [{**row, "palate": goods_palate(agent, inputs.catalog, row, state.current_time)} for row in rows]` → `return [{**row, "palate": None} for row in rows]` | `tests/integration/life/test_diet_repetition.py::test_one_portion_flows_from_the_palate_to_the_day_digest_input`、`tests/integration/life/test_diet_repetition.py::test_assistant_cards_carry_the_same_phrase` |
| `receipt_row_drops_palate` | `worldmock.recording_engine.projections.commerce.purchases::_receipt` | `("store_id", "quality", "palate")` → `("store_id", "quality")` | `tests/unit/footprints/test_purchases.py::test_food_receipt_rows_carry_the_palate_of_their_source` |
| `receipt_palate_not_certified` | `worldmock.recording_engine.validation.invariants::_receipt_invariants` | `_receipt_palate(order, data, receipt)` → `None` | `tests/integration/footprints/test_acs_invariants.py::test_receipt_export_authenticates_the_palate_of_each_food_receipt[row_differs]` |
| `store_palate_allowed_without_store` | `…invariants::_receipt_palate` | `order["fulfillment"] in {"pickup", "delivery"}` → `True` | `tests/unit/footprints/test_receipt_palate.py::test_store_fatigue_only_on_receipts_sold_by_a_store[instant-store_fatigued]` |
| `completion_palate_member_unchecked` | `worldmock.recording_engine.projections.activities.app_usage::_validate_completion_effects` | `or not _completion_palate(effects)` → `or False` | `tests/unit/footprints/test_app_usage.py::test_completion_effects_evidence_outside_the_contract_is_an_integrity_failure[palate-without-food]` |

放松需要那一笔「到 1 和 0 为止」的钳位不登记变异：去掉钳位的变体在 `ResourceLedger` 里抛 `ResourceLedgerError("OUT_OF_BOUNDS")`，它不是台账承认的杀死方式；钳位由 `test_relaxation_entry_amounts_and_limits` 的 0.97、1.0、0.02、0.0 四组断言守着。

裁决与变异的对照（每条裁决至少一项）：

| 裁决 | 守它的变异 |
| --- | --- |
| 1 吃腻、吃顺口算引擎给出的身体感觉 | `receipt_tail_dropped`、`meal_tail_dropped`、`answer_rows_without_palate` |
| 2 人设两项填四档 | `taste_level_accepts_any_word`、`taste_level_gets_a_default`、`previous_persona_version_accepted`、`fatigue_per_portion_medium_as_low`、`habit_per_portion_high_as_medium`、`persona_fatigue_sentence_swapped` |
| 3 两条线 | `familiar_wins_over_fatigued`、`taste_fatigue_half_life_one_day`、`taste_habit_half_life_two_weeks`、`habit_not_floored_at_zero`、`bad_quality_weight_as_medium`、`bad_portion_still_familiar` |
| 4 商铺一起做 | `store_row_counted_in_full`、`receipt_store_row_dropped`、`store_fatigue_judged_before_item`、`store_fatigue_after_familiar`、`store_palate_allowed_without_store` |
| 5 饮料算 | `drinks_not_eaten`、`drink_keeps_eat_wording`、`receipt_eats_goods_too` |
| 6 在家做饭和在地点吃的一餐算 | `meal_not_eaten`、`meal_counts_as_good_quality`、`unrated_quality_counted_as_good`、`meal_tail_dropped` |
| 7 吃腻、吃顺口改放松需要 | `fatigue_relaxation_as_familiar_amount`、`familiar_relaxation_raises_the_need`、`palate_entry_not_recorded`、`discomfort_pulse_ignores_the_world_value`、`receipt_row_drops_palate`、`receipt_palate_not_certified`、`completion_palate_member_unchecked` |
| 8 搜索候选纯打散 | `search_order_sorts_by_unit_price`、`unorderable_goods_mixed_into_the_order`、`search_order_ignores_the_search`、`assistant_search_order_keyed_by_the_activity`；翻页变异 `search_goods_ignores_offset_pagination` 仍被改写后的两条召回测试杀死 |
| 9 胃口清单一直显示 | `palate_shown_only_when_hungry`、`palate_changes_not_delivered`、`palate_list_uncapped` |
| 10 真实模型验收 | 不是代码规则，见「范围外」 |
| 细节 1 用了食材包的那顿按食材包认 | `kit_meal_eaten_under_the_content`、`cooking_ignores_the_received_kit`、`kit_copied_for_any_consumed_state`、`kit_recorded_for_any_reset_state`、`kit_reset_keeps_the_earliest_receipt`、`kit_goods_not_judged`，以及改写后的 `kit_sentence_left_out`、`terminal_result_lists_no_contents` |
| 细节 2 放松需要取固定数额 | `fatigue_relaxation_as_familiar_amount`（数额是常数 0.06），以及 `test_relaxation_entry_amounts_and_limits` 里吃前厌倦 3.5859 的一份仍恰加 0.06 的断言 |
| 版本 | 改写后的 `rules_version_still_five`、`world_schema_version_still_fifteen`、`export_schema_version_still_seven`，新增的 `previous_persona_version_accepted` |

### 不许拖延的守卫

本规格描述的任何一条行为没有实现，下面至少一处会失败，所以没有「之后再补」的余地：

- **每条行为一个具名测试。** 上面各表的每一行都是一个具体的测试节点，断言在函数体内。新文件与新用例都在默认的 `python -m pytest tests` 收集范围里；发布档拒绝跳过与预期失败，任何一条都不得标 `skip`、`xfail` 或在函数体里调用 `pytest.skip`。
- **静态台账守卫。** `tests/system/mutations/test_source_mutations.py` 核对台账每一项：名字不重复、原文在符号内恰出现一次、变异后能编译、每个杀手节点存在并会被收集且没有 skip 或 xfail。生产代码少写一处本规格的固定原文，或者少写一个杀手测试，这里就失败。
- **行为台账守卫。** `tests/system/mutations/test_dataset_acceptance.py` 先在原源码上跑全部杀手（必须全过），再逐项替换原文、要求杀手失败。行为只写了一半时，要么原源码上的杀手不过，要么变异活下来。
- **删除确实发生。** `tests/unit/life/test_kit_sentence.py::test_the_event_derivation_of_the_kit_is_gone` 断言事后推导的名字已不存在、读者签名已收窄；`test_single_source.py` 的 `OWNERS` 把每个新名字与迁来的 `ReliefLevel`、`FOOD_GOODS_CATEGORIES` 钉在唯一的文件上，旧位置或别处再定义一次即失败。
- **门禁。** 风格门禁（120 字符、50 行、5 个参数、带中文的 `@brief`）、覆盖门禁（分支覆盖不低于 85%，没有未覆盖的公共接口）、文档门禁与设计构建都在测试阶段整体跑一遍；生产代码里不出现 `NotImplementedError`、`TODO`、空的 `pass` 分支或「暂不支持」的报错，审查一轮按这一条逐文件核对。

### 测试阶段：基线重冻与查看器样例重录

两份整日基线 `tests/fixtures/dayrun-activity-baseline.json`、`tests/fixtures/dayrun-callback-baseline.json` 绑定代码身份、人设与目录摘要、
提示与工具指纹、事件、导出和时间线；查看器样例 `tests/fixtures/viewer-context.json` 逐字记着系统层与用户层。这次三样都会变，
按[总体架构](../../design/01-architecture.md)「工程验证」的双候选规程重冻、用真实宿主重录。全过程离线：整日脚本直接驱动引擎、用
`tests.frozen_inputs.fixture_metadata` 冻结的元数据，查看器录制用脚本化的 `ToolResponse`，都不连模型服务、不计费。

```mermaid
flowchart LR
    Edits["全部轨道合入：生产源码、夹具与设计改完"] --> Bump["核对夹具目录清单已是 rules_version 9；重算生活提示指纹写进三处钉值"]
    Bump --> Rec["四个独立进程各录一份整日候选"]
    Rec --> Freeze["freeze_rrs_baseline 比较两份候选后发布"]
    Freeze --> Viewer["重录查看器样例"]
    Viewer --> Check["跑基线、查看器录制与 Node 查看器测试"]
    Check -->|"之后又改了生产源码"| Rec
```

时机：在最后一处生产源码改动之后、全量测试之前做；代码身份覆盖 `src/**/*.py`、`pyproject.toml` 与 `uv.lock`，哪怕只改注释也要重录。
`scripts/render_day.py` 本次不改；改了它同样要重冻。审查修正阶段只要又改了生产源码，就再做一遍指纹重算、录制、发布、重录与核对
（目录清单只由轨道 F 升一次，这里只核对）。前提是工作树里的 `.work/environment-receipt.json` 与 `.python-version`、`requirements/lock.txt` 相符
（已核对：本工作树的回执存在且相符）。命令（Git Bash）：

```sh
WT=C:/Users/56865/OneDrive/Documents/HoldThatThgt/WorldMock/.work/wt/diet-repetition
PY="bash C:/Users/56865/OneDrive/Documents/HoldThatThgt/WorldMock/.work/tools/envrev/py.sh"
OUT=$WT/.work/diet-spec/freeze
cd "$WT"
# 轨道 F 已把两份夹具目录清单升到 9，这里只核对：应各打印一行 "rules_version":9
grep -o '"rules_version":[0-9]*' tests/fixtures/*/catalog/manifest.json
# 全部轨道合入后重算生活提示指纹，写进三处钉值
$PY -c "from worldmock.agents.prompt.life_prompt import life_prompt_sha256 as f; print(f(), f(True))"
# 四个独立进程，案例目录必须尚不存在
rm -rf "$OUT" && mkdir -p "$OUT"
$PY .work/diet-spec/tools/record_candidate.py activity "$OUT/activity-1" "$OUT/activity-1.json" &
$PY .work/diet-spec/tools/record_candidate.py activity "$OUT/activity-2" "$OUT/activity-2.json" &
$PY .work/diet-spec/tools/record_candidate.py callback "$OUT/callback-1" "$OUT/callback-1.json" &
$PY .work/diet-spec/tools/record_candidate.py callback "$OUT/callback-2" "$OUT/callback-2.json" &
wait
$PY scripts/freeze_rrs_baseline.py "$OUT/activity-1.json" "$OUT/activity-2.json" tests/fixtures/dayrun-activity-baseline.json
$PY scripts/freeze_rrs_baseline.py "$OUT/callback-1.json" "$OUT/callback-2.json" tests/fixtures/dayrun-callback-baseline.json
$PY .work/diet-spec/tools/record_viewer_context.py tests/fixtures/viewer-context.json
$PY -m pytest tests/system/lifecycle/test_complete_day_baseline.py tests/system/lifecycle/test_run_viewer_recording.py \
    tests/system/viewer/test_run_viewer.py -q -p no:cacheprovider
```

指纹那一行打印两个值：把第一个写进 `tests/unit/start_interfaces/test_system_layer_text.py` 的 `life_prompt_sha256()` 那一行，第二个写进
同文件 `life_prompt_sha256(True)` 那一行；第一个同时写进 `tests/integration/life/test_instant_fulfillment_and_gain.py` 与
`tests/integration/runtime/test_assistant_prompt_contract.py` 各一处无助手指纹钉值。这三个是测试文件，不进代码身份，写在录制之前或之后都
不影响基线；之后又改了生产源码时与基线一起重算。

两个录制工具都在工作树的 `.work/diet-spec/tools/`（不上库）：`record_candidate.py` 在一个进程里调
`tests.life.day_baseline_runtime.record_complete_day(MonkeyPatch(), case, ROOT, kind)`，把返回的候选按缩进 JSON 加换行写出，并设
`LITELLM_LOCAL_MODEL_COST_MAP=True`；`record_viewer_context.py` 在临时目录里用 `engine_factory_at` 起真实宿主，调
`tests.system.lifecycle.test_run_viewer_recording._recorded_viewer_requests`，断言两个请求键恰为 `action`、`in_loop`，把它们写成缩进 JSON
加换行。`freeze_rrs_baseline.py` 只在两份候选的人设摘要、配置摘要、环境身份、种子与摘要逐项相等且身份合法时原子写入目标；不相等时
目标保留原字节并报 `Complete-day candidates differ in inputs, environment, seed or summary`，这时查明不确定性的来源，不重试到相等为止。
本机上一次的耗时：两种整日在一个进程里共 29 秒，四个并行进程约 20 到 30 秒，每次发布不到 1 秒，查看器录制约 4 秒，核对的三个测试
文件约 70 秒。

## 范围外

只有提案自己放在外面的两件事：

- **WorldMock-Dataset 的重新发布。** 提案「落地边界」末段：「数据集：每个人物文件补两项，全部环境重新发布；目录文件不变。」那是另一个仓库的工作。本次合入后，数据集已发布的环境会被拒绝：清单是规则版本 8（`RULES_VERSION_MISMATCH`），人物文件是 `schema_version = 3`（`PERSONA_INVALID`，`schema_version: Input should be 4`）。数据集一侧要做的是每份人物文件写 `schema_version = 4` 并在 `[tastes]` 里补两个档位，每份目录清单写 `rules_version = 9` 并刷新身份，目录 JSONL 不改，再重新发布。本仓库只改自己 `tests/fixtures` 下的夹具环境。
- **三次计费运行。** 提案「怎样验收」的真实模型一条与裁决第 10 项：用 `0008` 环境、同一份目录，三类人设各跑 30 天，等实现完成、数据集补好人物文件，开跑前所有者再确认。本次交付不启动任何 `worldmock run`、`resume`、`replay`，门槛与参数校准也在那之后。

## 无人值守时采用的决定

提案与代码都没定死、由本规格按「与提案和现行设计最一致」取定的实现细节，合并去重如下。每一条都不改变提案的任何一条裁决。

| 问题 | 采用的处理 | 理由 |
| --- | --- | --- |
| 口味规则的代码放哪 | 数值在 `exchange_engine/definitions/constants.py`；纯函数在新模块 `exchange_engine/commerce/taste.py`；口味表模型在 `state/world/agent.py`；表的读写在新模块 `simulation_engine/body/palate.py`，收货与做完供餐的事共用 | 交换引擎只能导入基础模块，只能收发数值；`constants.py` 已是受规则版本约束的收货数值的家；纯函数仿 `operators.py` 单独成文件；读写人物状态与人设的编排只能在模拟引擎；两处写入各写一份会被判为函数克隆 |
| 四档类型的唯一归处 | `ReliefLevel` 原名原值从 `resource_engine/catalog/models.py` 迁到 `exchange_engine/definitions/types.py`，目录模型与人物声明都从那里导入 | 提案沿用内容缓解的四档，是同一个概念、同一个名字；`configuration.inputs.models` 是基础模块，只能导入基础模块，`types.py` 是双方都能导入的基础模块 |
| 饮食三类的唯一归处 | `FOOD_GOODS_CATEGORIES` 从 `observation/memory/categories.py` 迁到 `types.py` | 提案把品类绑在记忆层的饮食三类上；收货、短语与记录引擎认证都要读，记录引擎不能导入模拟引擎 |
| 感觉与结论的闭集 | `TasteFeeling = Literal["fatigued", "familiar"]`、`PalateVerdict = Literal["fatigued", "store_fatigued", "familiar"]`，都在 `types.py`；结果行另有 `untried`，只在机器行上，不进任何事件 | 状态里的短语表、记录引擎认证与提示 Schema 都要同一组代码 |
| 系数 1 | 常数 `TASTE_ITEM_COEFFICIENT = 1.0`，商品行与供餐的事那一行共用 | 提案「全部数值只在这里」；供餐的事那一行就是「这样东西」 |
| 口味表的形状 | `AgentState.taste_table: TasteTable{goods, contents, stores}`，三个 `dict[str, TasteRow]` 依次以商品身份、内容身份、实际卖出商铺的地点身份为键；`TasteRow{fatigue_stock, habit_stock, last_eaten_at}`；名称不存，显示时从冻结目录取 | 三类行的身份来自不同目录文件，可能字面相同，分开放不需要复合键；名称已在冻结目录里有唯一出处 |
| 档位都是 `none` 的人写不写行 | 写，存量为 0 | 提案「没有行就是尚未尝过；行只增不删」，没有按档位的例外 |
| 没有行、没有品质时怎样判 | 没有行时两个存量都按 0；没有品质的一份先按 `TASTE_UNRATED_QUALITY`（中）再算权重与「品质不是坏」 | 与公式一致；提案「没有品质，按中计」 |
| 读写函数的接口 | `stocks_at(row \| None, now) -> TasteStocks` 是「换算到此刻」的唯一实现；`settle_portion` 返回（新人物，结论证据，分录字典列表）；`Portion(kind, key, store_id, quality)` | 读者与写者共用一个换算；两个调用方都要分录字典，在一处转换避免重复 |
| 吃下一份的次序 | 按这一份之前、换算到此刻的存量定结论，再结算放松需要那一笔，最后写这一行与商铺行；同一秒第二份读第一份写下的存量 | 提案「按这一份吃下去之前的存量判断」「先结算原有效果，再结算这一笔」；写行与结算那一笔互不依赖 |
| 放松那一笔怎样记 | 分录原因 `palate:verdict`，常数 `PALATE_CAUSE` 在 `palate.py`；直接经 `ResourceLedger` 结算，不经 `body._flow_buffer` 与 `apply_relaxation_change`；排在这一份原有效果的分录之后；实得为 0 时证据照写、没有分录；上下界取 `RESOURCE_METAS["relaxation_need"]` | 提案要求带自己的原因；缓冲会把它卷进 `body_settlement`、原因也会变成 `relaxation:event`；分录数额必须为正；资源边界只在资源元信息里 |
| 同一秒的不适脉冲 | 脉冲数额按记录「结算后」S 与世界此刻 W 中较大的一个求，即 `min(0.10 × 新计费小时, 1 − S, 1 − W)`，记录与世界加同一个数额 | 吃腻那一笔是同一秒唯一能让 W 超过 S 的改动，不改会让世界越过 1、提交时中止；W 不大于 S 时与现行逐位相同 |
| 收货里吃下这一份排在哪 | `_receipt_effect` 与品质之后、换世界与 `reset_on_receipt` 之前；已送达的直接返回分支不吃 | 提案原有效果在前；顺口要看这份品质；放在重放守卫之后保证不双写 |
| 品质与商铺怎样交给编排 | 抽到的品质存局部变量；商铺直接用 `order.store_id` | 不从证据字典里 `.get`；`DeliveryState` 已保证驿站取件与即时到账的 `store_id` 为空 |
| 驿站取件与即时到账 | 照常定结论、写商品行（品质按中）、结算那一笔并登记在事件上；没有商铺行；不新增收货品质行，所以人物看不到半句，只经环境层清单与结果行感到 | 提案落地边界 04：收货结算（四种履约走同一入口）结算放松需要的一笔；「吃到腻的那一份略增放松需要」不看有没有显示行。这两种收货本来就没有收货品质行，提案也不新增行，所以人物只经环境层清单与结果行感到 |
| `goods_received.applied` 的含义 | 只是这一份原有效果；胃口数额只记在 `palate.applied` | 质量报告的食品利用率与导出收货行按原义读 |
| 事件上胃口结论的形状 | `null` 或恰 `{verdict, provided, applied}`；食品、零食、饮料的收货恒带键，商品类不带；完成效果第四个成员，`food` 为空时为 `null`；不另存「说的是哪样东西」 | 提案要应得与实得在同一事件上；`null` 恰好表达没有结论；与 `store_id`、`quality`「适用才写」同一做法；东西与店已在事件与活动快照上 |
| 完成效果第四个成员在哪里加 | `settle_completion` 在 `settle_completion_effects` 之后加；后者仍是只结算三个成员的纯身体函数 | 现有证据与测试不变，台账锚着的两个提前返回原文不动 |
| 供餐的事记在谁头上 | 活动 `kit` 带商品时写那件食材包商品的行；否则写刚做完的那条内容（系列是那一集）的行，名称是它的标题；不写商铺行，品质按中 | 提案与确认细节「按食材包认」；数据集里的「吃饭」「吃晚饭」「做早餐」是供餐那一集或那件事的标题 |
| 一项活动里两集都供餐 | 每次做完各吃一份、各有结论与那一笔；结束行按先后各写一次半句，相同的只写一次 | 半句与数额出自同一个结论，对每一份都成立；现有测试已构造过这种系列 |
| `KitUse` 的形状与归处 | `state/world/activity.py` 的 `FrozenModel`，只有 `goods_id`、`received_at`，同空或同不空；人物一侧以状态名为键；`settled_text.py` 的同名数据类删除 | 一个概念一个模型，人物与活动两处共用；状态名在人物一侧是键、在活动一侧由内容给出，再存一份是重复 |
| 所用的食材包存在活动的哪里 | 顶层字段 `ActivityState.kit`，接在 `travel_method_id` 之后，不放进 `data`，模型上不加按种类的检查 | `_continue` 在系列接下一集时重建 `data`，`data` 是闭集；`travel_method_id` 是按种类的顶层字段先例，它也不做种类检查 |
| 什么时候记、什么时候抄 | `reset_on_receipt` 在食材包状态的每次 `reset_to_cap`（已在上限也算）时经 `_record_kit` 记下，后到的顶掉先到的，记下的不删；`_consume` 在减 1 之后经 `_use_kit` 抄一份新对象进活动，从没被重置过时抄 `KitUse(goods_id=None, received_at=None)`；`start` 返回存好的活动 | 与被删除的推导逐条对应，三种食材包句与次数统计逐字不变；台账锚着的 `start` 调用行与 `gain` 那一行原文不动 |
| `_summary` 的条件 | `content.consumes_state != kit.state` 改为 `kit is None` | 地点活动只做一个单元，系列各集凭同一状态，旧条件在有食材包时恒成立，输出相同 |
| 沙盒与合并当场回传的结果 | `public_result(result, inputs)` 对所有调用方都读快照里的 `kit`，开始与结束做饭的当场回复带结果式食材包句 | 同一个公开投影；设计原文已写当场回复带这句；句子文字不变 |
| 删除的代码 | `KitTrack`、`EMPTY_KIT_TRACK`、`track_kits`、`settled_text` 自己定义的 `KitUse` 数据类（`kit_phrase` 的注解改为导入状态模型）、`ActivityFacts.kits`、`AgentEvents.kits`、`agent_events` 的 `states` 参数、`activity_facts`、`MemoryView.facts`，读者函数的全部 `kits` 参数，以及两条运行故障 | 提案删除事后推导「连同它的运行故障」，所用的食材包只剩一个出处；覆盖门禁不容公共接口残留 |
| 恢复时要不要按目录核对新状态 | 不核对；只做模型上的结构检查（`KitUse` 成对、`kit_resets` 的值带商品、存量有限非负、时刻非负、未知字段拒绝）；`validate_callback_states` 与 `activity_validation.py` 不改 | 引擎是唯一写入方，恢复要求环境身份逐字节相同，键不会悬空；`content_progress` 也不做这种核对；提案没要求；最简实现 |
| 换算时经过的秒数为负 | 不检查 | 世界时钟单调、行只在当前时刻写，是引擎自身不变量，不是数据集输入 |
| 唤醒规则 | 不改 `WAKE_TRIGGERS` 与唤醒判定；放松需要跨档沿用 `felt_band_change`；胃口清单不进四项体感 | 提案「不新增唤醒原因」「胃口不参与唤醒」 |
| 档位在结算时从哪读 | `persona_by_id[agent_id].tastes`；`BodyConfig` 不扩展；档位不进世界与运行清单 | `persona_by_id` 在每条结算路径上都有；设计 09 写明清单不存由人物卡片换算的值 |
| 商铺行的身份 | `order.store_id`，实际卖出的那家分店 | 品质按这家分店的评分抽；结果行显示的也是它 |
| 食材包商品的唯一定义 | `Catalog.kit_goods()`，`category_book` 与 `goods_palate` 都用它 | 提案把食材包列为四类之一；今天这个集合内联计算，一处定义避免第二份 |
| 环境层胃口的位置与形状 | 顶层键 `palate` 紧接 `body`，闭合对象 `{fatigued, familiar}`，两键总在、各可为空；不放进 `body` | 裁决 9 一直显示；放进 `body` 会混进唤醒比对和个人助手的 `_BODY_KEYS`；`tomorrow` 仍是最后一个键 |
| 清单的次序、上限与名称 | 按各自存量降序，再按名称码点序，再按行类（商品、供餐的事、商铺）与行键；各至多 `PALATE_LIST_LIMIT = 3`，常数在 `state/observation/labels.py`；商品名、内容标题、地点显示名；同名不去重 | 提案定了主次序与「各至多三个」；重放逐字节相同需要全序；上限要被 `agents.prompt.prompt_schemas` 导入，它不能导入模拟引擎 |
| 胃口变化怎样到日会话 | `_environment_changes` 的比对元组加 `palate`，变了整份写出；不新增唤醒原因 | 提案「清单内容变了才重发」「不额外叫醒」；每张清单至多三个名称，整份写出最简单 |
| 系统层的一段话 | 追加为生活规则第 23 条（下标 22），个人助手规则顺延为第 24 条；原文见「人物看到什么」 | 追加不动任何现有下标；话里讲清环境层、结果行短语与半句三处是身体感觉、怎么选仍由自己定，不含数字 |
| 人设层与卡片文本的两句话 | `REPEAT_FATIGUE_TEXTS`、`FAMILIAR_ATTACHMENT_TEXTS` 在 `persona_text.py`，值是提案表格原文；人设层 `tastes` 加两键；卡片文本在口味行之后加一行「同一样东西：〈句〉。〈句〉。」，计入 600 汉字 | 提案「人设层照所填档位各写一句话」；设计保证人设层字段都在卡片文本里，加载时的 600 汉字检查才覆盖它们；表头是「同一样东西」，格子里有「；」，不能并进口味行 |
| 收货句的半句 | `receipt_fields` 不变；新增 `receipt_palate(data)`；`receipt_phrase` 有 `palate` 键时接半句；进度层 `receipt` 记录多可选键 `palate` | `receipt_fields` 同时服务已核验经历，那里不带结论；进度层与今天条目共用同一份收货事实 |
| 做完那一行指哪一行 | 只指今天条目的结束行，〈胃口段〉接在〈食材段〉之后，短句、完整行、去标题行都带；终结结果的 `contents` 行与零点计划的结束句不加 | 提案「这句话进今天条目和零点日记」；落地边界点名的是今天条目那一行 |
| 结束行怎样读到结论 | 可分批的纯函数 `meal_palates(events, previous)` 读每条 `activity_progress` 完成效果证据里的 `palate`，缓存在 `AgentEvents.meal_palates`；直接取键，不用 `.get` | 条目文字只依赖窗口内已提交的事件，重放与恢复逐字节相同；分批读与一次读完相同 |
| 已核验经历与零点计划输入带不带半句 | 不带；`experience_sentence`、`activity_sentence`、`life_memory._fact_line` 与 `experiences.py` 的闭集不变；06 的「同一份收货事实」一句补限定 | 提案行 3 给「收货句」加半句，落地边界点名「收货品质行」：进度层 `receipt` 记录与今天条目的收货品质行是同一句 `receipt_phrase`，随之带半句；已核验经历的 `received` 事实（零点计划输入里的收货句也出自它）是闭集、不是这句话的出处，提案没有点名它，所以不带 |
| 日回顾模板的一句 | 插在「不替他编没写过的感受；」之后，原文见「人物看到什么」；个人助手变体的替换锚句不受影响 | 提案要求核验里带的胃口话照实写进日记；放在感受规则旁边，并化解与「不拿别的日子作比较」的冲突 |
| 子会话里有没有胃口 | 没有：`project_goods_row` 不加结论；`format_card_lines`（当时查到、当时咨询）不改；个人助手即时环境不带 `palate` | 提案「标签不进子会话」；个人助手经 `query_memories` 读今天条目全文，写进记忆行就会泄漏 |
| 胃口文字的唯一出处 | `state/observation/labels.py`：`PALATE_ROW_PHRASES`、`PALATE_TAILS`、`PALATE_LIST_LIMIT`、`palate_words`、`palate_variants`；Schema 的取值闭集由它们派生 | `agents` 不能导入模拟引擎，`state` 两边都能导入；单一归宿测试拒绝复制的表 |
| 结果行短语何时算、存什么 | `answer_goods_rows` 在完结那一秒对每行调 `goods_palate`，机器行存结论代码（含 `untried`）；`public_goods_row` 在 `product` 之后写文字，结论为空时不写键；`_SEARCH_ROW` 加七个写法的可选枚举 | 提案只在搜索完结与个人助手卡片两处附加；进度层、恢复载荷与导出读存下的值，读多少次都一样；文字规则只在一处 |
| 「卖它的这家店」 | 这一行自己的 `store_id`（`quote_goods` 选出、行上显示的那家）；没有店的行跳过店的判断 | 那是人物在行上看到的店，选店规则不动 |
| 四类商品怎样判 | `category in FOOD_GOODS_CATEGORIES` 或 `goods_id in Catalog.kit_goods()` | 与记忆层饮食商品同一组；`kit_states` 已排除 `gain_on_goods` |
| 随机键怎样变成次序 | 私有函数 `_search_order_draw` 取 `random_stream(random_state, f"search-order:{action_id}:{goods_id}")` 的第一个 `random()`，只为通过筛选的候选抽；排序键 `(not available, draw, goods_id)` | 与现有各随机键同一取流方式；每件一个数，与筛选、页码无关；`goods_id` 只作全序的平局裁决；键串只有一处 |
| 键里的 `action_id` | 搜索是 `search_world` 动作（活动的 `origin_action_id`）；个人助手是 `ask_assistant` 动作，`_catalog_spec_for_assistant` 已带进内部 `SearchTaskSpec`，个人助手代码不改 | 与搜索时长、个人助手时长同源；存在活动上，恢复与重放得到同一次序 |
| 地点行、按名称检索的目标清单与选店 | 都不动：`search_places` 仍按距离，`inspect_goods_offers` 仍按请求次序 | 提案只改商品候选次序 |
| 子会话提示要不要提次序或预算 | 不改；`search_prompt_sha256` 与工具指纹不变 | `query` 说明已写「预算」，`max_price_yuan` 已写「单价上限」；子会话隔离不变 |
| 两条长尾召回测试 | 改名，断言「各页并起来恰是全部候选、没有重复」，台账翻页变异的杀手节点同步改名，原文不动 | 打散后「贵的排在第 20 名以后」不再成立；并集断言与次序无关，`page = rows[:20]` 下仍失败 |
| 人物声明的字段与拒绝 | `tastes.repeat_fatigue`、`tastes.familiar_attachment`，类型 `ReliefLevel`，接在 `media` 之后，必填无缺省；`PersonaConfig.schema_version: Literal[4]`；拒绝原因由现有 `_persona_reason` 生成，不加新码 | 提案「必填，没有缺省值」；所有者不要数据集输入的兜底；字段集合变了要升号；现有写法已覆盖缺字段与闭集外的值 |
| 各结构号 | 规则 8 → 9、人物声明 3 → 4、世界 19 → 20、导出 11 → 12；运行清单 10、质量报告 13、目录格式 8、运行配置 5、事件与检查点信封 1 不变 | 设计 09「字段集合、取值闭集或可接受的取值域变了才升号」：导出的活动行多 `kit`、收货行多 `palate`、完成效果闭集由三变四；运行清单与质量报告的键集不变 |
| 夹具人物的档位 | 三份都写 `repeat_fatigue = "none"`、`familiar_attachment = "none"` | 两档都是 `none` 时结论恒空、清单恒空、没有那一笔，现有收货、放松与唤醒序列只因结构变化而改；各档行为由按用例设档的新测试覆盖；行照样写，整日基线仍覆盖序列化 |
| 夹具清单 | 只改 `rules_version` 为 9 并刷新 `catalog_content_sha256`；`format_version` 8 与 `environment_version` "4" 不变 | 目录文件不变；`environment_version` 是夹具环境自己的版本，许多测试钉着它 |
| 「核验同步」指什么 | 导出认证的收货检查（新增 `_receipt_palate`）与完成效果合同（四个成员与 `_completion_palate`）；已核验经历、`MEMORY.md`、零点计划的经历句与 `Fact Guard` 不变 | 提案点名的载体恰是收货事件、完成效果证据与导出收货行 |
| 认证查多深 | 出现性、行与事件相等、形状合法（共用 `valid_palate`）、`store_fatigued` 只在到店与外卖上；不重算分录、不复核定额、不重跑规则 | 与现有商铺、品质检查同一深度；重跑规则等于在记录引擎里再写一遍口味规则 |
| 查看器 | 代码不改，包括 `tools/run-viewer-context.js` 的环境层说明；只在测试阶段重录 `tests/fixtures/viewer-context.json` | 新键在原始事件行里已可见，没有写法读这些证据；环境层说明是概述（已不列天气），不是逐项清单；提案没有提查看器 |
| 评估工具与 07 的做饭定义 | 不改 | 它们按独立性要求从导出事件自行推导，`reset_to_cap` 与 `consume_on_start` 事件不变 |
| 设计章节的分工 | 02 新增顶层一节「吃腻与吃顺口」放全部数值与收货、供餐的结论规则；04 放写入次序、食材包存放、搜索次序与结果行结论；06 放人物看到的全部中文；系统层规则与日回顾模板的逐字原文只在代码里，06 写话题；手册 `personas.md` 写档位怎么填，`resources.md`、`evaluation.md` 改版本号，`runtime.md` 的种子句加 `search-order` | 提案落地边界逐行对应；「收货与费用」后面还有配送与出行公式表，做成子节会把它们收进去；06 现行约定「规则文字只在系统层写一次，逐字原文只在代码里」 |
| 00 概述 | 「地图中的消费行为」加一句，「算法与工程背书总表」加一行，注明半衰期与档位数值是未经真实运行校准的实验假设 | 提案写明参数是按公式算出的实验假设 |
| 含义表的时刻怎样读 | 「当晚」「当天晚上」是 18:00；「第 N 天（中午）」是当天 12:00 吃之前；「歇一天」是那天不吃、次日 12:00 检查；「吃上 N 回算常吃」是第 N 份之后达到 1、第 N − 1 份之后不到 1；「还记 X 天」是停下后第 X − 1 天 12:00 仍顺口、第 X 天不顺口 | 这是唯一让表里每一格都成立的读法，例如低档隔天吃按「吃下之后」读是第 9 份，与「八九回」一致 |
| 三类人表与「同一串进食记录」 | 三类人表每份品质好、每天午饭前判；「同一串进食记录」用每三天一回、60 天那一串，三类人共用 | 死忠守旧客「第三天起」只在品质好时成立；天天吃时日常轮换客一直腻，看不出「先腻后回馋」 |
| 「基本不会对整家店腻」「几乎顿顿腻着吃」怎样断言 | 低档商铺行 60 天里午饭前与 13:00 都不腻，只在第 10 天起刚吃下的至多 41.5 分钟里过线；低档在家第 5 至 30 天每一份都腻 | 这是精确算出的结果，「基本」「几乎」指的正是它 |
| 期望品质权重怎样算 | 用生产的 `goods_quality` 与 `TASTE_QUALITY_WEIGHTS`，对标准正态 20000 个中点分位数作确定性求积 | 不在测试里重抄品质阈值，结果确定，误差不超过 0.00015 |
| 新测试放在哪 | 纯函数 `tests/unit/exchange/test_taste_rules.py`；写路径 `tests/unit/life/test_palate_portion.py`；含义场景 `tests/unit/life/test_taste_table.py`；读一侧 `tests/unit/life/test_palate_lists.py`；集成按行为分 `test_palate_receipts.py`、`test_palate_meals.py`、`test_palate_layer.py`、`test_diet_repetition.py`、`test_search_order.py`、`test_diet_isolation.py`、`test_palate_export.py` 等 | 新文件按轨道分开，互不同改一个文件；集成测试仿 `test_delivery_weather_and_quality.py` 的写法 |
| 测试怎样设档 | 每条用例自己设档（`engine_factory(mutate=...)`、`edit_persona` 或直接构造），新帮手 `stage_taste_table` 布置口味表 | 测试不依赖夹具人物的档位 |
| 源码变异 | 每条裁决至少一项，见「验收」的对照表；钳位不登记；补人物声明旧号守卫 `previous_persona_version_accepted`；`kit_from_the_earliest_reset` 退役 | 提案「按裁决定下的每条规则登记一项」；钳位变体抛 `ResourceLedgerError`，不是台账承认的杀死方式；人物声明这次升号，补上与运行配置同型的守卫 |
| 跨轨道的共享文件 | `tests/dataset_acceptance.py` 与 `tests/unit/engineering/test_single_source.py` 归轨道 G，条目由本规格逐字给出 | 每个文件恰属一条轨道；台账原文与登记名字已在本规格里定死，实现轨道照写即可 |
| 重冻的时机与工具 | 全部生产改动之后、全量测试之前，用 `.work/diet-spec/tools/` 下的录制与门禁副本；审查修正又改了生产源码就再做一遍 | 基线绑定代码身份，哪怕改注释也失效；原 `gate.py` 会把耗时写进基线检出，本流程不能写那里 |
| 本规格里的设计正文引文 | 「设计文档改动」里要照抄进设计正文与手册的文字放在代码块里，链接按目标文件所在目录书写 | 照抄进目标文件后链接即可解析；放在代码块里，本规格自身没有失效链接 |
| 起草稿里没有采用的做法 | 活动 `kit` 只许 `interact` 的模型检查、恢复时按目录核对 `kit_resets` 与活动 `kit`、改 `tools/run-viewer-context.js`、钳位变异、重复的商铺系数与不适脉冲变异、`test_persisted_dataset_contract.py` 的新用例都不做 | 与上面各条取定的做法冲突或重复；一个规则只登记一处 |
| 系统层那一条要不要说「胃口变了不单独叫醒」 | 不说；06「提示与工具」的话题摘要也不列这一项 | 提案只要系统层说明环境层胃口与结果行短语是身体感觉、怎么选仍由自己定；不叫醒是引擎行为，已在 06「环境层」写明、04 的唤醒表不列它，不另加模型输入 |
| 手册转不转载 06 的两个口味档位表 | 不转载：`personas.md` 链接到[人物](../../design/06-agent.md)「人物身份与画像」的表；商铺系数也只链接到交换引擎；三类人表、稳定节奏表与在家天天吃同一顿表照写 | AGENTS.md「每条规则只维护一处」；本章约定人物看到的中文只写在 06、数值只写在 02；后三张表是填档位用的说明，不是规则 |
| `test_location_meal_export.py`、`test_grocery_export.py` 改不改 | 不改，不列入任何轨道 | 现有断言不读完成效果的成员个数，篡改用例删的是 `social_relief`、`relaxation_relief`，在四成员合同下照样被拒；胃口证据的导出与拒绝已由 `test_palate_export.py` 与 `test_app_usage.py` 覆盖 |
| 生活提示指纹的字面钉值由谁填 | 测试阶段第 1 步在全部轨道合入后用 `life_prompt_sha256` 重算，写进三个测试文件的钉值；轨道 D 不填 | 指纹绑定 `LAYER_SCHEMAS`，其中的胃口取值闭集与上限来自轨道 C 的 `labels.py`，并行的轨道 D 算不出最终值；钉值在测试文件里，不进代码身份 |
| 驿站取件与即时到账那一笔怎样验 | `test_palate_receipts.py::test_a_tired_station_pickup_or_instant_portion_still_settles_the_entry` 断言结论、末尾分录与数额，并断言进度层与今天条目没有这一份的收货品质行 | 上面「驿站取件与即时到账」一条取定的行为要有具名测试 |
| 「饮料算」的守卫 | 台账加 `drinks_not_eaten`（饮食三类去掉 `drink`），由 `test_a_tired_drink_is_relieved_before_the_palate_entry` 杀死 | 裁决 5 含两部分：饮料写口味表、短语换「喝」；后者已有 `drink_keeps_eat_wording`，前者原先没有变异守着 |
