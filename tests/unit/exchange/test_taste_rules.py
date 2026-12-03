"""口味规则的纯函数：两个存量按各自半衰期换算，一份加 c·φ 与 c·α·w(q) 且习惯存量不低于 0，两条线都含等号、腻优先，
一份的胃口结论按这样东西腻、这家店腻、这样东西顺口且品质不是坏的次序取，结论对应放松需要的方向与定额
（docs/design/02-exchange-engine.md「吃腻与吃顺口」）。"""

import pytest

from worldmock.exchange_engine.commerce.taste import (
    TasteStocks, decayed_stocks, fed_stocks, palate_relaxation, palate_verdict, taste_feeling)
from worldmock.exchange_engine.definitions.constants import (
    TASTE_FATIGUE_PER_PORTION, TASTE_HABIT_PER_PORTION, TASTE_QUALITY_WEIGHTS)


def test_stocks_halve_after_one_half_life():
    """过 36 小时厌倦存量恰为一半、习惯存量为 2 ** (−36 / 504) 倍；过 21 天习惯存量恰为一半；过 0 秒原样。"""
    stocks = TasteStocks(2.0, 3.0)
    after_fatigue_half_life = decayed_stocks(stocks, 36 * 3600)
    assert after_fatigue_half_life.fatigue == 1.0
    assert after_fatigue_half_life.habit == pytest.approx(3.0 * 2 ** (-36 / 504), abs=1e-12)
    assert decayed_stocks(stocks, 21 * 86400).habit == 1.5
    assert decayed_stocks(stocks, 0) == stocks


@pytest.mark.parametrize("level", ["none", "low", "medium", "high"])
@pytest.mark.parametrize("coefficient", [1.0, 0.5])
@pytest.mark.parametrize("quality", ["好", "中", "坏"])
def test_a_portion_adds_coefficient_times_level_amounts(level, coefficient, quality):
    """一份把厌倦存量加 c·φ、习惯存量加 c·α·w(q)；两个档位分别取重样厌倦度与熟店依恋度那一档的数值。"""
    fed = fed_stocks(TasteStocks(0.3, 2.0), coefficient, level, level, quality)
    assert fed.fatigue == pytest.approx(0.3 + coefficient * TASTE_FATIGUE_PER_PORTION[level], abs=1e-12)
    assert fed.habit == pytest.approx(
        2.0 + coefficient * TASTE_HABIT_PER_PORTION[level] * TASTE_QUALITY_WEIGHTS[quality], abs=1e-12)


def test_habit_never_goes_below_zero():
    """习惯存量 0.5 的一行、熟店依恋度高、品质坏：结算后习惯存量是 0.0；厌倦存量照常加上一份，不受这个下限影响。"""
    fed = fed_stocks(TasteStocks(0.2, 0.5), 1.0, "high", "high", "坏")
    assert fed.habit == 0.0
    assert fed.fatigue == pytest.approx(0.2 + 2.2, abs=1e-12)


def test_both_lines_are_inclusive_and_fatigue_wins():
    """厌倦存量恰为 1 是腻；不腻、习惯存量恰为 1 是顺口；两条线都过时是腻；两者都不到 1 没有感觉。"""
    assert taste_feeling(TasteStocks(1.0, 0.0)) == "fatigued"
    assert taste_feeling(TasteStocks(0.9999, 1.0)) == "familiar"
    assert taste_feeling(TasteStocks(1.2, 3.0)) == "fatigued"
    assert taste_feeling(TasteStocks(0.9999, 0.9999)) is None


def test_palate_verdict_priority():
    """这样东西腻先于店腻；店腻先于这样东西顺口；顺口而品质坏没有结论；中档品质顺口照样是顺口；都不成立没有结论。"""
    tired, familiar, plain = TasteStocks(1.5, 0.0), TasteStocks(0.0, 1.5), TasteStocks(0.5, 0.5)
    assert palate_verdict(tired, tired, "好") == "fatigued"
    assert palate_verdict(familiar, tired, "好") == "store_fatigued"
    assert palate_verdict(familiar, None, "好") == "familiar"
    assert palate_verdict(familiar, None, "坏") is None
    assert palate_verdict(familiar, None, "中") == "familiar"
    assert palate_verdict(plain, plain, "好") is None


def test_palate_relaxation_per_verdict():
    """腻（这样东西或这家店）给放松需要加 0.06，顺口减 0.05。"""
    assert palate_relaxation("fatigued") == ("source", 0.06)
    assert palate_relaxation("store_fatigued") == ("source", 0.06)
    assert palate_relaxation("familiar") == ("drain", 0.05)
