"""@brief 按职责保存现有定义与纯计算。"""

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


def prompt_summary(text: str, limit: int = PROMPT_SUMMARY_LIMIT) -> str:
    """@brief 折叠连续空白为单个空格并替换半角竖线，超出码点上限时截断并追加省略号。"""
    cleaned = " ".join(text.split()).replace("|", "｜")
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[:limit]}…"
