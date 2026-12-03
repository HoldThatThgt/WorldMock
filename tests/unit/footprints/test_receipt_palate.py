"""@brief 收货认证里的胃口结论：「这家店腻了」只出现在有实际卖出商铺的到店与外卖上
（docs/design/05-recording-engine.md「数字足迹」）。"""

from __future__ import annotations

import logging

import pytest

from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.validation.invariants import _receipt_palate

#: 胃口结论不合合同时的那一句英文错误。
PALATE_ERROR = "Goods receipt palate disagrees with its order or source"
#: 每种结论那一笔的定额：腻 0.06，顺口 0.05。
_PROVIDED = {"fatigued": 0.06, "store_fatigued": 0.06, "familiar": 0.05}


def _drink_receipt(fulfillment: str, verdict: str | None) -> tuple[dict, dict, dict]:
    """@brief 一张饮料订单、它的收货事件 data 与导出的收货行；事件与行带同一份胃口结论（verdict 为 None 时是 null）。
    到店与外卖由四季便利卖出，快递取件与即时到账没有商铺、没有品质。"""
    store_id = "store" if fulfillment in {"pickup", "delivery"} else None
    order = {"order_id": "order", "agent_id": 1, "goods_id": "lemon-tea", "category": "drink", "quantity": 1,
             "fulfillment": fulfillment, "store_id": store_id, "destination_id": "home", "received_at": 100}
    palate = None if verdict is None else {"verdict": verdict, "provided": _PROVIDED[verdict],
                                           "applied": _PROVIDED[verdict]}
    sold = {} if store_id is None else {"store_id": store_id, "quality": "好"}
    data = {"kind": "goods_received", "order_id": "order", "goods_id": "lemon-tea", "category": "drink",
            "quantity": 1, "destination_id": "home", "provided": 0.1, "applied": 0.1, "efficiency": None,
            **sold, "palate": palate}
    receipt = {"fact_kind": "receipt", "agent_id": 1, "order_id": "order", "received_at": 100,
               "goods_id": "lemon-tea", "category": "drink", "quantity": 1, **sold, "palate": palate,
               "provided": 0.1, "applied": 0.1, "source_event_id": "event-received"}
    return order, data, receipt


@pytest.mark.parametrize("fulfillment,verdict", [(f, v) for f in ("pickup", "delivery", "station_pickup", "instant")
                                                 for v in ("fatigued", "store_fatigued", "familiar", None)])
def test_store_fatigue_only_on_receipts_sold_by_a_store(fulfillment, verdict, caplog):
    """@brief 四种履约 × 三种结论与 null：快递取件与即时到账写「这家店腻了」先写错误日志再拒绝；到店与外卖的
    「这家店腻了」与其余组合都通过。"""
    order, data, receipt = _drink_receipt(fulfillment, verdict)
    if verdict == "store_fatigued" and fulfillment in {"station_pickup", "instant"}:
        with caplog.at_level(logging.ERROR), pytest.raises(IntegrityError, match=f"^{PALATE_ERROR}$"):
            _receipt_palate(order, data, receipt)
        assert PALATE_ERROR in caplog.text
    else:
        assert _receipt_palate(order, data, receipt) is None
