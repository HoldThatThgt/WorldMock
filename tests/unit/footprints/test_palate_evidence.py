"""@brief 胃口结论证据的形状判定 valid_palate：收货认证与完成效果合同共用的唯一一处
（docs/design/05-recording-engine.md「事件与来源」）。"""

from __future__ import annotations

import pytest

from worldmock.recording_engine.events.models import valid_palate

#: 一份腻着吃的合法证据：放松需要加了整份定额。
_FATIGUED = {"verdict": "fatigued", "provided": 0.06, "applied": 0.06}


@pytest.mark.parametrize("value,store_sold", [
    pytest.param(None, False, id="null"),
    pytest.param(None, True, id="null-sold-by-a-store"),
    pytest.param(_FATIGUED, False, id="fatigued"),
    pytest.param({"verdict": "familiar", "provided": 0.05, "applied": 0.05}, False, id="familiar"),
    pytest.param({"verdict": "store_fatigued", "provided": 0.06, "applied": 0.06}, True, id="store-fatigued"),
    pytest.param({"verdict": "fatigued", "provided": 0.06, "applied": 0.06}, True, id="fatigued-sold-by-a-store"),
    pytest.param({"verdict": "fatigued", "provided": 0.06, "applied": 0.0}, False, id="applied-zero"),
    pytest.param({"verdict": "familiar", "provided": 0.05, "applied": 0.02}, False, id="applied-clamped"),
    pytest.param({"verdict": "fatigued", "provided": 0.06, "applied": 0.06}, False, id="applied-equals-provided"),
    pytest.param({"verdict": "familiar", "provided": 1, "applied": 0}, False, id="integer-numbers"),
])
def test_null_and_each_verdict_of_the_current_shape_are_valid(value, store_sold):
    """@brief null、三种结论（这家店腻了只在有实际卖出商铺时）、实得为 0、实得等于定额都是合法证据。"""
    assert valid_palate(value, store_sold) is True


@pytest.mark.parametrize("value,store_sold", [
    pytest.param({**_FATIGUED, "goods_id": "lemon-tea"}, True, id="extra-key"),
    pytest.param({"verdict": "fatigued", "provided": 0.06}, True, id="applied-missing"),
    pytest.param({"verdict": "fatigued"}, True, id="only-the-verdict"),
    pytest.param({}, True, id="empty-object"),
    pytest.param({**_FATIGUED, "verdict": "untried"}, True, id="untried"),
    pytest.param({**_FATIGUED, "verdict": None}, True, id="null-verdict"),
    pytest.param({**_FATIGUED, "verdict": "Fatigued"}, True, id="verdict-case"),
    pytest.param({**_FATIGUED, "verdict": "store_fatigued"}, False, id="store-fatigued-without-a-store"),
    pytest.param({**_FATIGUED, "provided": True}, True, id="provided-boolean"),
    pytest.param({**_FATIGUED, "applied": False}, True, id="applied-boolean"),
    pytest.param({**_FATIGUED, "provided": 0, "applied": 0}, True, id="provided-zero"),
    pytest.param({**_FATIGUED, "provided": -0.06, "applied": 0}, True, id="provided-negative"),
    pytest.param({**_FATIGUED, "applied": 0.07}, True, id="applied-above-provided"),
    pytest.param({**_FATIGUED, "applied": -0.01}, True, id="applied-negative"),
    pytest.param({**_FATIGUED, "provided": float("nan")}, True, id="provided-nan"),
    pytest.param({**_FATIGUED, "applied": float("nan")}, True, id="applied-nan"),
    pytest.param({**_FATIGUED, "provided": float("inf")}, True, id="provided-inf"),
    pytest.param({**_FATIGUED, "applied": float("-inf")}, True, id="applied-negative-inf"),
    pytest.param({**_FATIGUED, "provided": "0.06"}, True, id="provided-string"),
    pytest.param({**_FATIGUED, "applied": "0.06"}, True, id="applied-string"),
    pytest.param({**_FATIGUED, "applied": None}, True, id="applied-null"),
    pytest.param("fatigued", True, id="bare-verdict-string"),
    pytest.param(["fatigued", 0.06, 0.06], True, id="list"),
    pytest.param(0.06, True, id="number"),
])
def test_every_shape_outside_the_contract_is_invalid(value, store_sold):
    """@brief 多键、少键、结论是尝试代码或 null、没有商铺时的这家店腻了、定额为布尔或不为正、实得大于定额或为负、
    非有限数、数写成字符串、不是对象：逐项不合法。"""
    assert valid_palate(value, store_sold) is False
