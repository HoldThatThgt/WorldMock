"""@brief 已付款外卖真实送达和快递到站的唯一入口。"""

import logging

from worldmock.foundation.errors import BusinessRuleError
from worldmock.state.world.kinds import ActivityKind, FulfillmentKind
from worldmock.state.world.world import WorldState, active_activities
from worldmock.simulation_engine.commerce.fulfillment.receipt import ReceiptOutcome, settle_receipt

_LOGGER = logging.getLogger(__name__)


def deliver_order(state: WorldState, context, order_id: str) -> ReceiptOutcome:
    """@brief 快递只到站不收货，睡中外卖暂存 arrived 待醒来收货；重复到站无效果，未付款不配送。"""
    if order_id not in state.deliveries:
        _LOGGER.error("Order not found for delivery: %s", order_id)
        raise BusinessRuleError("ORDER_NOT_FOUND")
    order = state.deliveries[order_id]
    if order.status != "pending":
        return ReceiptOutcome(state, order, ())
    if order.paid_at is None:
        _LOGGER.error("Unpaid order cannot be delivered: %s", order_id)
        raise BusinessRuleError("ORDER_NOT_PAID")
    if state.current_time < order.arrival_due_at():
        _LOGGER.error("Order delivery is not due yet: %s", order_id)
        raise BusinessRuleError("DELIVERY_NOT_DUE")
    if order.fulfillment == FulfillmentKind.STATION_PICKUP:
        return _stage_arrival(state, order_id, "ready_for_pickup")
    asleep = any(item.kind == ActivityKind.SLEEP for item in active_activities(state, order.agent_id))
    if order.fulfillment == FulfillmentKind.DELIVERY and asleep:
        return _stage_arrival(state, order_id, "arrived")
    return settle_receipt(state, context, order_id)


def _stage_arrival(state: WorldState, order_id: str, status: str) -> ReceiptOutcome:
    """@brief 将待配送订单写入到达时刻与暂存状态，不触发收货与进食效果。"""
    order = state.deliveries[order_id].model_copy(
        update={"status": status, "arrived_at": state.current_time}, deep=True,
    )
    changed = state.model_copy(update={"deliveries": {**state.deliveries, order_id: order}}, deep=True)
    return ReceiptOutcome(changed, order, ())
