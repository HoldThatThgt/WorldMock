"""@brief 按职责保存现有定义与纯计算。"""

from collections.abc import Mapping
from types import MappingProxyType

from worldmock.exchange_engine.conditions.activity_rules import ACTIVITY_ACTIONS
from worldmock.exchange_engine.definitions.constants import WALKING_TRAVEL_METHOD_ID

#: 动作在人物可见内容中的固定中文标签；出行的说法来自出行方式名称。
ACTION_LABELS = {"purchase": "购买", "sleep": "睡觉", "interact": "进行", "search": "搜索", "assistant": "咨询"}

ACTIVITY_KIND_LABELS = {
    "sleep": "睡觉", "travel": "出行", "interact": "互动", "purchase": "购买",
    "search": "搜索", "assistant": "个人助手",
}

ACTIVITY_DOING_LABELS = {
    "sleep": "睡觉", "travel": "赶路", "interact": "互动", "purchase": "买东西",
    "search": "搜索", "assistant": "咨询",
}

ENGLISH_KIND_NAMES = frozenset({*ACTIVITY_KIND_LABELS, *ACTIVITY_DOING_LABELS, *ACTIVITY_ACTIONS,
                              WALKING_TRAVEL_METHOD_ID})

#: 个人助手提问在核验短句、时间线与查看器中的默认最大 Unicode 码点长度。
PROMPT_SUMMARY_LIMIT = 24

#: 胃口结论 → 搜索结果行与个人助手商品卡片上的短语（docs/design/06-agent.md「进度、待办与记忆」goods_rows 的 palate）。
PALATE_ROW_PHRASES = MappingProxyType({"fatigued": "刚吃过有点腻", "store_fatigued": "这家店最近吃得多",
                                       "familiar": "常吃顺口", "untried": "尚未尝过"})
#: 胃口结论 → 收货句与做完供餐的事那一行末尾的半句，不含前导「，」（docs/design/06-agent.md「今天条目」〈胃口段〉）。
PALATE_TAILS = MappingProxyType({"fatigued": "连着吃有些腻了", "store_fatigued": "这家店连着吃有些腻了",
                                 "familiar": "还是吃惯的老味道"})
#: 环境层胃口两张名称清单各自的上限。
PALATE_LIST_LIMIT = 3
#: 执念结论 → 搜索结果行与个人助手商品卡片上的短语。
CRAVING_ROW_PHRASES = MappingProxyType({"on_mind": "心里惦记", "itching": "心痒难耐"})
#: 执念结论 → 收货句末尾或无品质收货行的圆梦半句，不含前导「，」。
CRAVING_TAILS = MappingProxyType({"on_mind": "惦记多日，总算到手了", "itching": "心心念念好久，总算拿下了"})
#: 环境层心念两张名称清单各自的上限。
CRAVING_LIST_LIMIT = 3


def prompt_summary(text: str, limit: int = PROMPT_SUMMARY_LIMIT) -> str:
    """@brief 折叠连续空白为单个空格并替换半角竖线，超出码点上限时截断并追加省略号。"""
    cleaned = " ".join(text.split()).replace("|", "｜")
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[:limit]}…"


def palate_words(text: str, category: str) -> str:
    """@brief 胃口说法按商品品类定稿：饮料把「吃」换成「喝」，其余品类原样。"""
    return text.replace("吃", "喝") if category == "drink" else text


def palate_variants(table: Mapping[str, str]) -> tuple[str, ...]:
    """@brief 一张胃口说法表的全部写法（原样与饮料写法，去重，按表序），作提示 Schema 的取值闭集。"""
    return tuple(dict.fromkeys(text for phrase in table.values() for text in (phrase, palate_words(phrase, "drink"))))
