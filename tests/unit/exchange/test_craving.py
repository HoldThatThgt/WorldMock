"""执念规则的纯函数测试：十天半衰期衰减、四档线索增益与上限钳位、净冲动强度公式、三道前置门禁、
两档分界线与圆梦放松需要额外缓解（docs/design/02-exchange-engine.md「心里惦记与心痒难耐」）。"""

import math

import pytest

from worldmock.exchange_engine.commerce.craving import (
    CravingContext,
    CravingGate,
    craving_feeling,
    craving_relaxation,
    decayed_craving,
    fed_craving,
    net_impulse,
)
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
from worldmock.recording_engine.events.models import valid_craving


def test_decayed_craving_halves_every_ten_days():
    """十天半衰期衰减精确减半，零秒或零存量原样返回且不产生负值。"""
    assert decayed_craving(2.0, CRAVING_HALF_LIFE_SECONDS) == pytest.approx(1.0, abs=1e-12)
    assert decayed_craving(2.0, 2 * CRAVING_HALF_LIFE_SECONDS) == pytest.approx(0.5, abs=1e-12)
    assert decayed_craving(1.5, 0) == 1.5
    assert decayed_craving(0.0, 86400) == 0.0


@pytest.mark.parametrize("level", ["none", "low", "medium", "high"])
def test_fed_craving_scales_by_level_and_clamps_to_max_stock(level):
    """线索叠加按冲动敏感度四档增益累加并钳位到 CRAVING_MAX_STOCK。"""
    assert fed_craving(0.4, 0.5, level) == pytest.approx(
        min(CRAVING_MAX_STOCK, 0.4 + CRAVING_CUE_GAIN[level] * 0.5), abs=1e-12
    )
    assert fed_craving(CRAVING_MAX_STOCK - 0.1, 10.0, level) <= CRAVING_MAX_STOCK


def test_net_impulse_combines_relaxation_window_and_budget_resistance():
    """净冲动强度按烦闷、临期双因子放大后扣除与单价余额比成正比的预算阻力。"""
    ctx = CravingContext(
        relaxation_need=0.5,
        window_urgent=True,
        price_fen=20000,
        balance_fen=100000,
        impulse_sensitivity="medium",
    )
    expected = (
        1.2 * (1.0 + CRAVING_RELAXATION_BOOST * 0.5 + CRAVING_WINDOW_BOOST)
        - CRAVING_BUDGET_RESISTANCE["medium"] * (20000 / 100000)
    )
    assert net_impulse(1.2, ctx) == pytest.approx(expected, abs=1e-12)

    zero_bal = CravingContext(0.0, False, 100, 0, "high")
    assert net_impulse(2.0, zero_bal) == pytest.approx(2.0 - CRAVING_BUDGET_RESISTANCE["high"] * 100.0, abs=1e-12)


def test_craving_feeling_enforces_three_gates_and_thresholds():
    """三道前置门禁与惦记/心痒两条含等号阈值严格生效。"""
    base_ctx = CravingContext(0.0, False, 1000, 10000000, "high")
    assert craving_feeling(CRAVING_ITCH_LINE + 0.5, base_ctx, CravingGate(suppressed=True)) is None

    none_ctx = CravingContext(0.0, False, 1000, 10000000, "none")
    assert craving_feeling(2.5, none_ctx, CravingGate()) is None

    # 余额不足：仅凭存量是否达惦记线封顶 on_mind，即使净冲动因极低余额为负。
    unaffordable_ctx = CravingContext(0.0, False, 50000, 100, "high")
    assert craving_feeling(CRAVING_MIND_LINE, unaffordable_ctx, CravingGate(unaffordable=True)) == "on_mind"
    assert craving_feeling(CRAVING_MIND_LINE - 0.01, unaffordable_ctx, CravingGate(unaffordable=True)) is None

    # 未开售：最高封顶 on_mind，不升至 itching。
    assert craving_feeling(2.5, base_ctx, CravingGate(before_sale=True)) == "on_mind"
    assert craving_feeling(0.5, base_ctx, CravingGate(before_sale=True)) is None

    # 正常可售且负担得起：按 1.0 与 1.8 分界（含等号）。
    zero_price_ctx = CravingContext(0.0, False, 0, 10000, "medium")
    assert craving_feeling(CRAVING_MIND_LINE - 1e-6, zero_price_ctx, CravingGate()) is None
    assert craving_feeling(CRAVING_MIND_LINE, zero_price_ctx, CravingGate()) == "on_mind"
    assert craving_feeling(CRAVING_ITCH_LINE - 1e-6, zero_price_ctx, CravingGate()) == "on_mind"
    assert craving_feeling(CRAVING_ITCH_LINE, zero_price_ctx, CravingGate()) == "itching"


def test_craving_relaxation_returns_drain_amounts():
    """圆梦放松缓解方向恒为 drain，两档应得分别为 0.12 与 0.25。"""
    assert craving_relaxation("on_mind") == ("drain", CRAVING_MIND_RELIEF)
    assert craving_relaxation("itching") == ("drain", CRAVING_ITCH_RELIEF)


def test_valid_craving_accepts_closed_verdicts_and_rejects_malformed_shapes():
    """收货执念证据校验接受 null 与两档合法对象，拒绝非字典、错键、布尔/非有限数与越界数值。"""
    assert valid_craving(None) is True
    assert valid_craving({"verdict": "on_mind", "provided": 0.12, "applied": 0.12}) is True
    assert valid_craving({"verdict": "itching", "provided": 0.25, "applied": 0.0}) is True
    for bad in (
        "itching",
        {"verdict": "on_mind", "provided": 0.12},
        {"verdict": "on_mind", "provided": True, "applied": 0.1},
        {"verdict": "on_mind", "provided": math.nan, "applied": 0.1},
        {"verdict": "on_mind", "provided": 0.12, "applied": math.inf},
        {"verdict": "fatigued", "provided": 0.12, "applied": 0.12},
        {"verdict": "on_mind", "provided": 0.0, "applied": 0.0},
        {"verdict": "on_mind", "provided": 0.12, "applied": 0.2},
    ):
        assert valid_craving(bad) is False
