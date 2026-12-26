"""@brief 商品的固定品类、公开名称、收货品质与胃口结论，以及内容缓解与口味共用的四档档位。"""

from types import MappingProxyType
from typing import Literal


#: 实际收货使用四种固定品类。
GoodsCategory = Literal["snack", "meal", "drink", "goods"]

#: 到店或外卖的每份商品在收货时确定一档品质。
GoodsQuality = Literal["好", "中", "坏"]

#: 四档档位：内容的放松与社交缓解（目录内容行），以及人物声明口味里的重样厌倦度与熟店依恋度。
ReliefLevel = Literal["none", "low", "medium", "high"]

#: 饮食三类：收货写口味表、胃口短语与记忆层归饮食都按它判断。
FOOD_GOODS_CATEGORIES = frozenset({"meal", "snack", "drink"})

#: 口味表一行此刻的感觉：腻（厌倦存量达到腻线）、顺口（不腻而且习惯存量达到顺口线）。
TasteFeeling = Literal["fatigued", "familiar"]

#: 一份吃下去时的胃口结论：这样东西腻了、卖它的这家店腻了、这样东西吃顺口了。
PalateVerdict = Literal["fatigued", "store_fatigued", "familiar"]

#: 执念表一行此刻的感觉：心里惦记（跨过惦记线）、心痒难耐（跨过心痒线）。
CravingFeeling = Literal["on_mind", "itching"]

#: 非饮食非食材包商品真实收货时的执念圆梦结论。
CravingVerdict = Literal["on_mind", "itching"]


GOODS_CATEGORY_LABELS = MappingProxyType({
    "snack": "零食", "meal": "食品", "drink": "饮料", "goods": "商品",
})
