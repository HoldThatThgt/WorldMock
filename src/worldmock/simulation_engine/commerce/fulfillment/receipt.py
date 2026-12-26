"""@brief 到店、外卖和本人驿站取件共用恰好一次真实收货结算。"""

from __future__ import annotations

from dataclasses import dataclass
import logging

from worldmock.foundation.errors import BusinessRuleError, PreconditionError
from worldmock.foundation.randomness import random_stream
from worldmock.exchange_engine.definitions.body_constants import RESOURCE_METAS
from worldmock.exchange_engine.definitions.types import FOOD_GOODS_CATEGORIES, GoodsQuality
from worldmock.exchange_engine.commerce.operators import evaluate_goods_receipt, goods_quality
from worldmock.recording_engine.events.models import EventDraft
from worldmock.simulation_engine.body.craving import settle_craving_receipt
from worldmock.simulation_engine.body.palate import Portion, settle_portion
from worldmock.simulation_engine.scheduling.callbacks.callbacks import reset_on_receipt
from worldmock.state.world.agent import AgentState
from worldmock.state.world.kinds import ActivityKind, FulfillmentKind
from worldmock.state.world.orders import DeliveryState
from worldmock.state.world.world import WorldState, active_activities
from worldmock.simulation_engine.commerce.purchase.purchase_offers import present_location
from worldmock.exchange_engine.ledger.ledger_models import FlowEntry
from worldmock.exchange_engine.ledger.ledger import ResourceLedger

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ReceiptOutcome:
    """@brief 一笔真实收货的世界、订单与本人事件。"""

    #: 已结算世界。
    state: WorldState
    #: 订单权威终态。
    order: DeliveryState
    #: 本人恰好一次收货证据。
    receipts: tuple[EventDraft, ...]


def settle_receipt(state: WorldState, context, order_id: str) -> ReceiptOutcome:
    """@brief 已送达重放无效果，未付款永不收货，到站仅本人在站领取；食品、零食、饮料在这一份原有的效果与品质之后
    吃下这一份（docs/design/04-simulation-engine.md「购买、付款与收货」）。"""
    if order_id not in state.deliveries:
        raise BusinessRuleError("ORDER_NOT_FOUND")
    order = state.deliveries[order_id]
    if order.status == "delivered":
        return ReceiptOutcome(state, order, ())
    _require_receipt(state, order)
    arrived = order.arrived_at if order.arrived_at is not None else state.current_time
    order = order.model_copy(update={"status": "delivered", "arrived_at": arrived,
                                     "received_at": state.current_time}, deep=True)
    owner = state.agents[order.agent_id]
    pre_relaxation = owner.body.relaxation_need
    body, evidence = _receipt_effect(owner.body, order, context)
    quality = None
    if order.fulfillment in {FulfillmentKind.PICKUP, FulfillmentKind.DELIVERY}:
        stream = random_stream(state.random_state, f"goods-quality:{order.order_id}")
        quality = goods_quality(context.catalog.locations[order.store_id].rating, stream)
        evidence.update(store_id=order.store_id, quality=quality)
    owner = owner.model_copy(update={"body": body}, deep=True)
    if order.category in FOOD_GOODS_CATEGORIES:
        owner = _eat_portion(owner, order, quality, evidence, context)
    else:
        owner = _settle_craving(state, owner, order, (pre_relaxation, evidence), context)
    changed = state.model_copy(update={"deliveries": {**state.deliveries, order_id: order},
        "agents": {**state.agents, owner.agent_id: owner}}, deep=True)
    draft = EventDraft(event_type="environment_event", occurred_at=state.current_time,
        agent_id=order.agent_id, source_kind="environment", visibility="agent",
        data=_receipt_data(state, order, evidence))
    reset = reset_on_receipt(changed, context.catalog, draft)
    context.callback_causes.update(reset.causes)
    return ReceiptOutcome(reset.state, order, (draft, *reset.drafts))


def _eat_portion(owner: AgentState, order: DeliveryState, quality: GoodsQuality | None, evidence: dict,
                 context) -> AgentState:
    """@brief 吃下收到的这一份：商品一行，有实际卖出分店时另写分店一行；胃口结论记进证据，那一笔接在原有分录之后。"""
    portion = Portion(kind="goods", key=order.goods_id, store_id=order.store_id, quality=quality)
    owner, palate, flows = settle_portion(owner, context.persona_by_id[owner.agent_id].psychology.drives, portion,
                                          order.received_at)
    evidence["palate"] = palate
    evidence["resource_flows"].extend(flows)
    return owner


def _settle_craving(
    state: WorldState,
    owner: AgentState,
    order: DeliveryState,
    payload: tuple[float, dict],
    context,
) -> AgentState:
    """@brief 商品类收货结算圆梦执念结论与额外放松缓解，并把结果与分录记入收货证据。"""
    pre_relaxation, evidence = payload
    owner, craving, flows = settle_craving_receipt(state, context.inputs, owner, order, pre_relaxation)
    evidence["craving"] = craving
    evidence["resource_flows"].extend(flows)
    return owner


def _require_receipt(state: WorldState, order: DeliveryState) -> None:
    """@brief 付款、到期与人物清醒是收货必要事实；取件须已到本站。"""
    if order.paid_at is None or order.status == "cancelled":
        _LOGGER.error("Unpaid or cancelled order cannot be received: %s", order.order_id)
        raise BusinessRuleError("ORDER_NOT_PAID")
    if state.current_time < order.arrival_due_at():
        _LOGGER.error("Order receipt precedes delivery due time: %s", order.order_id)
        raise BusinessRuleError("DELIVERY_NOT_DUE")
    if any(item.kind == ActivityKind.SLEEP for item in active_activities(state, order.agent_id)):
        _LOGGER.error("Goods receipt cannot be settled while the recipient is asleep")
        raise BusinessRuleError("RECIPIENT_ASLEEP")
    if order.fulfillment == FulfillmentKind.STATION_PICKUP:
        if order.status != "ready_for_pickup":
            raise PreconditionError("PARCEL_NOT_READY", ["parcel_ready"],
                                    public_reason="No parcels are ready for you at this station.")
        if present_location(state, order.agent_id) != order.destination_id:
            raise PreconditionError("ACTIVITY_PRECONDITION_UNMET", ["required_location_id"],
                                    public_reason="Parcel collection requires presence at the named parcel station.")


def _receipt_effect(body, order: DeliveryState, context) -> tuple:
    """@brief 食品按真实睡眠不足效率补能；饮料和商品只缓解放松需要。"""
    if order.category in {"snack", "meal"}:
        return _food_effect(body, order, context)
    provided = evaluate_goods_receipt(order.category, order.quantity)
    applied = min(provided, body.relaxation_need)
    flows = []
    changed = body.model_copy(deep=True)
    if applied:
        owner = f"agent:{order.agent_id}"
        entry = FlowEntry("relaxation_need", owner, "drain", applied, "goods:receipt", order.received_at)
        settled = ResourceLedger([RESOURCE_METAS["relaxation_need"]]).apply([entry],
            {("relaxation_need", owner): body.relaxation_need})
        changed = body.model_copy(update={"relaxation_need": settled[("relaxation_need", owner)]}, deep=True)
        flows = [{"resource": entry.resource, "owner": owner, "direction": entry.direction,
                  "amount": entry.amount, "cause": entry.cause}]
    return changed, {"provided": provided, "applied": applied, "efficiency": None, "resource_flows": flows}


def _food_effect(body, order: DeliveryState, context) -> tuple:
    """@brief 食品收货经唯一的食品进账函数 food_intake 结算，它自己取走这一笔的分录、applied 取登记的数额之和；
    这里只给分录盖上人物身份、拼出 resource_flows（docs/design/05-recording-engine.md「事件与来源」）。"""
    from worldmock.simulation_engine.body.body import food_intake

    provided = evaluate_goods_receipt(order.category, order.quantity)
    changed, intake, entries = food_intake(body, provided, context.bodies[order.agent_id])
    flows = [{"resource": entry.resource, "owner": f"agent:{order.agent_id}", "direction": entry.direction,
              "amount": entry.amount, "cause": entry.cause} for entry in entries]
    return changed, {**intake, "resource_flows": flows}


def _receipt_data(state: WorldState, order: DeliveryState, evidence: dict) -> dict:
    """@brief 收货证据同时保留实际目的地与人物当秒位置和睡眠事实。"""
    asleep = any(item.kind == ActivityKind.SLEEP for item in active_activities(state, order.agent_id))
    return {"kind": "goods_received", "order_id": order.order_id, "payer_id": order.agent_id,
            "goods_id": order.goods_id, "category": order.category, "quantity": 1,
            "destination_id": order.destination_id,
            "recipient_location_id": present_location(state, order.agent_id),
            "recipient_asleep": asleep, **evidence}
