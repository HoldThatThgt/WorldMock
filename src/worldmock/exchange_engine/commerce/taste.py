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
