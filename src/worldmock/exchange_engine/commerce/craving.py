"""@brief 执念规则：存量只读换算、线索叠加、净冲动强度、前置门禁分档与圆梦放松缓解。

纯函数，只收发存量、处境上下文与门禁标记，不读世界；常数只在 definitions/constants.py
（docs/design/02-exchange-engine.md「心里惦记与心痒难耐」）。
"""

from __future__ import annotations

from dataclasses import dataclass

from worldmock.exchange_engine.definitions.constants import (
    CRAVING_BUDGET_RESISTANCE,
    CRAVING_CUE_GAIN,
    CRAVING_HALF_LIFE_SECONDS,
    CRAVING_ITCH_LINE,
    CRAVING_ITCH_RELIEF,
    CRAVING_MAX_STOCK,
    CRAVING_MIND_LINE,
    CRAVING_MIND_RELIEF,
    CRAVING_RELAXATION_BOOST,
    CRAVING_WINDOW_BOOST,
)
from worldmock.exchange_engine.definitions.types import CravingFeeling, CravingVerdict, ReliefLevel
from worldmock.exchange_engine.ledger.ledger_models import DRAIN_DIRECTION


@dataclass(frozen=True, slots=True)
class CravingContext:
    """@brief 计算净冲动强度所需的当刻处境与商品单价上下文。"""

    #: 当刻放松需要水位（0 至 1）。
    relaxation_need: float
    #: 是否处于距售卖截止不超过视野且已开售的临期窗口。
    window_urgent: bool
    #: 单件商品价格（分）。
    price_fen: int
    #: 人物当前或等效可用余额（分）。
    balance_fen: int
    #: 人物冲动敏感度四档枚举。
    impulse_sensitivity: ReliefLevel


@dataclass(frozen=True, slots=True)
class CravingGate:
    """@brief 执念分档前的三道前置门禁标记。"""

    #: 停售、已付款在途或凭证状态达上限时直接抑制。
    suppressed: bool = False
    #: 尚未到达售卖开始时刻时最高封顶心里惦记。
    before_sale: bool = False
    #: 当前余额低于单件商品单价时最高封顶心里惦记。
    unaffordable: bool = False


def decayed_craving(stock: float, elapsed_seconds: int) -> float:
    """@brief 只读换算：过了 elapsed_seconds 秒之后的执念存量，按十天半衰期指数衰减。"""
    if stock <= 0.0 or elapsed_seconds <= 0:
        return max(0.0, stock)
    return stock * (2.0 ** (-elapsed_seconds / CRAVING_HALF_LIFE_SECONDS))


def fed_craving(stock: float, cue_pulse: float, impulse_sensitivity: ReliefLevel) -> float:
    """@brief 线索写入：在已衰减至当刻的存量上叠加 φ_i · c_cue 并钳位至 CRAVING_MAX_STOCK。"""
    gain = CRAVING_CUE_GAIN[impulse_sensitivity]
    return min(CRAVING_MAX_STOCK, max(0.0, stock) + gain * cue_pulse)


def net_impulse(stock: float, context: CravingContext) -> float:
    """@brief 净冲动强度：执念存量乘以烦闷与临期放大因子后扣除预算阻力。"""
    amplifier = (
        1.0
        + CRAVING_RELAXATION_BOOST * context.relaxation_need
        + (CRAVING_WINDOW_BOOST if context.window_urgent else 0.0)
    )
    resistance = CRAVING_BUDGET_RESISTANCE[context.impulse_sensitivity] * (
        context.price_fen / max(context.balance_fen, 1)
    )
    return stock * amplifier - resistance


def craving_feeling(stock: float, context: CravingContext, gate: CravingGate) -> CravingFeeling | None:
    """@brief 过三道前置门禁后按惦记线与心痒线切分两档执念体感。"""
    if gate.suppressed or context.impulse_sensitivity == "none":
        return None
    if gate.unaffordable:
        return "on_mind" if stock >= CRAVING_MIND_LINE else None
    impulse = net_impulse(stock, context)
    if gate.before_sale:
        return "on_mind" if impulse >= CRAVING_MIND_LINE else None
    if impulse >= CRAVING_ITCH_LINE:
        return "itching"
    if impulse >= CRAVING_MIND_LINE:
        return "on_mind"
    return None


def craving_relaxation(verdict: CravingVerdict) -> tuple[str, float]:
    """@brief 圆梦收货结论对应放松需要的一笔额外缓解，返回（分录方向，应得）。"""
    amount = CRAVING_ITCH_RELIEF if verdict == "itching" else CRAVING_MIND_RELIEF
    return DRAIN_DIRECTION, amount
