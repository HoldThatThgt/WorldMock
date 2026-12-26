"""@brief 执念表的读写：线索叠加、环境层与卡片只读换算、收货圆梦结算与售卖截止遗憾结算。

@note 规则与数值只在 exchange_engine/commerce/craving.py 与 definitions/constants.py
      （docs/design/02-exchange-engine.md「心里惦记与心痒难耐」）；本模块负责人物执念表与世界状态的衔接。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import logging

from worldmock.configuration.inputs.environment import EnvironmentInputs
from worldmock.exchange_engine.commerce.craving import (
    CravingContext,
    CravingGate,
    craving_feeling,
    craving_relaxation,
    decayed_craving,
    fed_craving,
    net_impulse,
)
from worldmock.exchange_engine.definitions.body_constants import RESOURCE_METAS
from worldmock.exchange_engine.definitions.constants import (
    CRAVING_CONTENT_PULSE,
    CRAVING_MIND_LINE,
    CRAVING_MISSED_RELAXATION,
    CRAVING_WINDOW_HORIZON_SECONDS,
)
from worldmock.exchange_engine.definitions.types import CravingFeeling
from worldmock.exchange_engine.ledger.ledger import ResourceLedger
from worldmock.exchange_engine.ledger.ledger_models import SOURCE_DIRECTION, FlowEntry
from worldmock.foundation.errors import IntegrityError
from worldmock.recording_engine.events.models import RESOURCE_FLOWS_FIELD, EventDraft
from worldmock.resource_engine.catalog.models import Catalog, Content, Goods
from worldmock.state.observation.labels import CRAVING_LIST_LIMIT
from worldmock.state.world.agent import AgentState, BodyState, CravingRow, CravingTable
from worldmock.state.world.orders import DeliveryState
from worldmock.state.world.world import WorldState

_LOGGER = logging.getLogger(__name__)
#: 圆梦收货额外放松需要分录的原因。
CRAVING_FULFILLED_CAUSE = "craving:fulfilled"
#: 错过售卖截止窗口遗憾放松需要分录的原因。
CRAVING_MISSED_CAUSE = "craving:missed"
#: 放松需要的资源元信息。
_RELAXATION = RESOURCE_METAS["relaxation_need"]


@dataclass(frozen=True, slots=True)
class _CravingCandidate:
    """@brief 环境层心念清单的一个达线候选商品。"""

    #: 商品唯一身份。
    goods_id: str
    #: 商品展示名称。
    name: str
    #: 执念两档体感。
    feeling: CravingFeeling
    #: 当刻净冲动强度。
    impulse: float
    #: 关联的 gain_on_goods 凭证状态名元组。
    gain_states: tuple[str, ...]


def stock_at(table: CravingTable, goods_id: str, now: int) -> float:
    """@brief 只读换算：执念表一行在 now 这一刻衰减后的存量，不写回；未入表返回 0.0。"""
    row = table.rows.get(goods_id)
    if row is None:
        return 0.0
    if now < row.last_cued_at:
        _LOGGER.error("Craving stock evaluated before last_cued_at for %s: %d < %d", goods_id, now, row.last_cued_at)
        raise IntegrityError("Craving stock timestamp precedes last_cued_at")
    return decayed_craving(row.craving_stock, now - row.last_cued_at)


def window_is_urgent(goods: Goods, now: int, timezone_name: str) -> bool:
    """@brief 商品是否处于已开售且距售卖截止不超过临期视野的窗口内。"""
    if goods.sale_window is None:
        return False
    starts = goods.sale_window.starts_epoch(timezone_name)
    ends = goods.sale_window.ends_epoch(timezone_name)
    if starts is not None and now < starts:
        return False
    if ends is None or now >= ends:
        return False
    return (ends - now) <= CRAVING_WINDOW_HORIZON_SECONDS


def pulse_goods_cues(
    state: WorldState,
    inputs: EnvironmentInputs,
    agent_id: int,
    goods_ids: Sequence[str],
    cue_pulse: float,
) -> AgentState:
    """@brief 对本轮命中的去重商品集合执行线索蓄能写入，返回更新后的人物副本。"""
    agent = state.agents[agent_id]
    level = inputs.persona_by_id[agent_id].psychology.drives.impulse_sensitivity
    if level == "none" or not goods_ids:
        return agent
    catalog, now, tz = inputs.catalog, state.current_time, inputs.config.timezone
    eligible_ids = catalog.craving_goods()
    gain_map = catalog.gain_states_by_goods()
    rows = dict(agent.craving_table.rows)
    changed = False
    for goods_id in dict.fromkeys(goods_ids):
        if goods_id not in eligible_ids:
            continue
        _, ended = _sale_window_status(catalog.goods[goods_id], now, tz)
        if ended or _has_in_transit_order(state, agent_id, goods_id) or _gain_state_capped(
            agent, catalog, goods_id, gain_map
        ):
            continue
        current = stock_at(agent.craving_table, goods_id, now)
        rows[goods_id] = CravingRow(craving_stock=fed_craving(current, cue_pulse, level), last_cued_at=now)
        changed = True
    if not changed:
        return agent
    return agent.model_copy(update={"craving_table": CravingTable(rows=rows)}, deep=True)


def pulse_content_cues(
    state: WorldState,
    inputs: EnvironmentInputs,
    agent_id: int,
    content: Content,
) -> AgentState:
    """@brief 完整消费一条内容后，匹配标题与摘要中的商品线索词并施加内容线索脉冲。"""
    catalog = inputs.catalog
    haystack = f"{content.title} {content.summary}".casefold()
    matched = [
        goods_id
        for goods_id in sorted(catalog.craving_goods())
        if (kws := catalog.goods[goods_id].cue_keywords) and any(kw.casefold() in haystack for kw in kws)
    ]
    if not matched:
        return state.agents[agent_id]
    return pulse_goods_cues(state, inputs, agent_id, matched, CRAVING_CONTENT_PULSE)


def craving_lists(state: WorldState, inputs: EnvironmentInputs, agent_id: int) -> dict[str, list[str]]:
    """@brief 环境层的心念清单：按净冲动排序、共享凭证状态去重并截取两档名称清单，只读不写表。"""
    agent = state.agents[agent_id]
    catalog = inputs.catalog
    eligible_ids = catalog.craving_goods()
    gain_map = catalog.gain_states_by_goods()
    candidates: list[_CravingCandidate] = []
    for goods_id in sorted(agent.craving_table.rows):
        if goods_id not in eligible_ids:
            continue
        feeling, impulse = _craving_eval(state, inputs, agent_id, goods_id, gain_map)
        if feeling is None:
            continue
        candidates.append(_CravingCandidate(
            goods_id=goods_id,
            name=catalog.goods[goods_id].name,
            feeling=feeling,
            impulse=impulse,
            gain_states=gain_map.get(goods_id, ()),
        ))
    ordered = sorted(candidates, key=lambda item: (-item.impulse, item.name, item.goods_id))
    kept: list[_CravingCandidate] = []
    claimed: set[str] = set()
    for item in ordered:
        if item.gain_states and claimed.intersection(item.gain_states):
            continue
        kept.append(item)
        claimed.update(item.gain_states)
    on_mind = [item.name for item in kept if item.feeling == "on_mind"][:CRAVING_LIST_LIMIT]
    itching = [item.name for item in kept if item.feeling == "itching"][:CRAVING_LIST_LIMIT]
    return {"on_mind": on_mind, "itching": itching}


def goods_craving(
    state: WorldState,
    inputs: EnvironmentInputs,
    agent_id: int,
    goods_id: str,
) -> CravingFeeling | None:
    """@brief 交还人物的一行商品的只读执念结论：仅适用于非饮食非食材包商品。"""
    catalog = inputs.catalog
    if goods_id not in catalog.craving_goods():
        return None
    if goods_id not in state.agents[agent_id].craving_table.rows:
        return None
    feeling, _ = _craving_eval(state, inputs, agent_id, goods_id, catalog.gain_states_by_goods())
    return feeling


def settle_craving_receipt(
    state: WorldState,
    inputs: EnvironmentInputs,
    owner: AgentState,
    order: DeliveryState,
    pre_relaxation: float,
) -> tuple[AgentState, dict | None, list[dict]]:
    """@brief 非饮食商品收货的圆梦结算：清零执念行并按圆梦档位追加放松需要缓解。"""
    catalog = inputs.catalog
    if order.goods_id not in catalog.craving_goods():
        return owner, None, []
    now, tz = order.received_at, inputs.config.timezone
    stock = stock_at(owner.craving_table, order.goods_id, now)
    goods = catalog.goods[order.goods_id]
    level = inputs.persona_by_id[owner.agent_id].psychology.drives.impulse_sensitivity
    urgent = window_is_urgent(goods, order.paid_at, tz) or window_is_urgent(goods, now, tz)
    ctx = CravingContext(
        relaxation_need=pre_relaxation,
        window_urgent=urgent,
        price_fen=goods.price_fen,
        balance_fen=state.accounts[owner.balance_account_id] + order.total_price_fen,
        impulse_sensitivity=level,
    )
    verdict = craving_feeling(stock, ctx, CravingGate())
    body, evidence, flows = owner.body, None, []
    if verdict is not None:
        direction, provided = craving_relaxation(verdict)
        delta = (direction, provided, CRAVING_FULFILLED_CAUSE)
        body, applied, flows = _apply_relaxation(body, owner.agent_id, delta, now)
        evidence = {"verdict": verdict, "provided": provided, "applied": applied}
    table = owner.craving_table
    if order.goods_id in table.rows:
        rows = {**table.rows, order.goods_id: CravingRow(craving_stock=0.0, last_cued_at=now)}
        table = CravingTable(rows=rows)
    changed = owner.model_copy(update={"body": body, "craving_table": table}, deep=True)
    return changed, evidence, flows


def upcoming_craving_expiry_times(state: WorldState, inputs: EnvironmentInputs) -> list[int]:
    """@brief 返回所有仍具惦记以上存量且未购入的限时商品售卖截止时刻（用于时钟边界调度）。"""
    catalog, now, tz = inputs.catalog, state.current_time, inputs.config.timezone
    eligible_ids = catalog.craving_goods()
    gain_map = catalog.gain_states_by_goods()
    times: list[int] = []
    for agent_id, agent in state.agents.items():
        if inputs.persona_by_id[agent_id].psychology.drives.impulse_sensitivity == "none":
            continue
        for goods_id, row in agent.craving_table.rows.items():
            if goods_id not in eligible_ids or row.craving_stock <= 0.0:
                continue
            window = catalog.goods[goods_id].sale_window
            ends = None if window is None else window.ends_epoch(tz)
            if ends is None or not (now < ends <= state.end_time):
                continue
            if _has_paid_order(state, agent_id, goods_id) or _gain_state_capped(agent, catalog, goods_id, gain_map):
                continue
            if decayed_craving(row.craving_stock, ends - row.last_cued_at) >= CRAVING_MIND_LINE:
                times.append(ends)
    return times


def settle_expired_cravings(
    state: WorldState,
    inputs: EnvironmentInputs,
    prev_time: int,
    target_epoch: int,
) -> tuple[WorldState, list[EventDraft]]:
    """@brief 在时钟跨过售卖截止时刻时清零未购执念行、施加遗憾脉冲并产出 craving_expired 事件草稿。"""
    changed = state
    drafts: list[EventDraft] = []
    agents = dict(changed.agents)
    any_updated = False
    for agent_id in sorted(agents):
        updated, emitted = _expire_agent_cravings(changed, inputs, agent_id, (prev_time, target_epoch))
        if updated is not agents[agent_id]:
            agents[agent_id] = updated
            any_updated = True
        drafts.extend(emitted)
    if any_updated:
        changed = changed.model_copy(update={"agents": agents}, deep=True)
    return changed, drafts


def _expire_agent_cravings(
    state: WorldState,
    inputs: EnvironmentInputs,
    agent_id: int,
    window: tuple[int, int],
) -> tuple[AgentState, list[EventDraft]]:
    """@brief 结算单名人物在 (prev_time, target_epoch] 内跨越售卖截止的全部限时执念商品。"""
    prev_time, target_epoch = window
    agent = state.agents[agent_id]
    if inputs.persona_by_id[agent_id].psychology.drives.impulse_sensitivity == "none":
        return agent, []
    catalog, tz = inputs.catalog, inputs.config.timezone
    eligible_ids = catalog.craving_goods()
    gain_map = catalog.gain_states_by_goods()
    rows = dict(agent.craving_table.rows)
    body, drafts, mutated = agent.body, [], False
    for goods_id in sorted(rows):
        row = rows[goods_id]
        if goods_id not in eligible_ids or row.craving_stock <= 0.0:
            continue
        sale_window = catalog.goods[goods_id].sale_window
        ends = None if sale_window is None else sale_window.ends_epoch(tz)
        if ends is None or not (prev_time < ends <= target_epoch):
            continue
        at_end = stock_at(agent.craving_table, goods_id, ends)
        rows[goods_id] = CravingRow(craving_stock=0.0, last_cued_at=target_epoch)
        mutated = True
        if _has_paid_order(state, agent_id, goods_id) or _gain_state_capped(agent, catalog, goods_id, gain_map):
            continue
        if at_end < CRAVING_MIND_LINE:
            continue
        delta = (SOURCE_DIRECTION, CRAVING_MISSED_RELAXATION, CRAVING_MISSED_CAUSE)
        body, applied, flows = _apply_relaxation(body, agent_id, delta, target_epoch)
        drafts.append(_expired_event_draft(agent_id, goods_id, applied, flows, target_epoch))
    if not mutated:
        return agent, []
    return agent.model_copy(update={"body": body, "craving_table": CravingTable(rows=rows)}, deep=True), drafts


def _expired_event_draft(
    agent_id: int,
    goods_id: str,
    applied: float,
    flows: list[dict],
    occurred_at: int,
) -> EventDraft:
    """@brief 构造错过商品售卖截止窗口的 craving_expired 环境事件草稿。"""
    return EventDraft(
        event_type="environment_event",
        occurred_at=occurred_at,
        agent_id=agent_id,
        source_kind="environment",
        visibility="agent",
        caused_by=[],
        data={
            "kind": "craving_expired",
            "goods_id": goods_id,
            "provided": CRAVING_MISSED_RELAXATION,
            "applied": applied,
            RESOURCE_FLOWS_FIELD: flows,
        },
    )


def _craving_eval(
    state: WorldState,
    inputs: EnvironmentInputs,
    agent_id: int,
    goods_id: str,
    gain_map: Mapping[str, tuple[str, ...]],
) -> tuple[CravingFeeling | None, float]:
    """@brief 单件商品的只读执念分档与净冲动强度计算。"""
    agent = state.agents[agent_id]
    catalog, now, tz = inputs.catalog, state.current_time, inputs.config.timezone
    goods = catalog.goods[goods_id]
    before_sale, ended = _sale_window_status(goods, now, tz)
    suppressed = (
        ended
        or _has_in_transit_order(state, agent_id, goods_id)
        or _gain_state_capped(agent, catalog, goods_id, gain_map)
    )
    balance = state.accounts[agent.balance_account_id]
    level = inputs.persona_by_id[agent_id].psychology.drives.impulse_sensitivity
    ctx = CravingContext(
        relaxation_need=agent.body.relaxation_need,
        window_urgent=window_is_urgent(goods, now, tz),
        price_fen=goods.price_fen,
        balance_fen=balance,
        impulse_sensitivity=level,
    )
    gate = CravingGate(suppressed=suppressed, before_sale=before_sale, unaffordable=balance < goods.price_fen)
    stock = stock_at(agent.craving_table, goods_id, now)
    return craving_feeling(stock, ctx, gate), net_impulse(stock, ctx)


def _sale_window_status(goods: Goods, now: int, timezone_name: str) -> tuple[bool, bool]:
    """@brief 返回商品当前是否尚未开售与是否已过售卖截止时刻。"""
    if goods.sale_window is None:
        return False, False
    starts = goods.sale_window.starts_epoch(timezone_name)
    ends = goods.sale_window.ends_epoch(timezone_name)
    return (starts is not None and now < starts), (ends is not None and now >= ends)


def _has_in_transit_order(state: WorldState, agent_id: int, goods_id: str) -> bool:
    """@brief 人物是否已有该商品的已付款在途订单（尚未送达或领取）。"""
    return any(
        order.agent_id == agent_id
        and order.goods_id == goods_id
        and order.paid_at is not None
        and order.status not in {"delivered", "cancelled"}
        for order in state.deliveries.values()
    )


def _has_paid_order(state: WorldState, agent_id: int, goods_id: str) -> bool:
    """@brief 人物是否已成功购入过该商品（任意已付款且未取消订单）。"""
    return any(
        order.agent_id == agent_id
        and order.goods_id == goods_id
        and order.paid_at is not None
        and order.status != "cancelled"
        for order in state.deliveries.values()
    )


def _gain_state_capped(
    agent: AgentState,
    catalog: Catalog,
    goods_id: str,
    gain_map: Mapping[str, tuple[str, ...]],
) -> bool:
    """@brief 商品关联的任一 gain_on_goods 凭证状态是否已达上限。"""
    return any(
        agent.callback_states.get(name, 0) >= catalog.callback_states[name].cap
        for name in gain_map.get(goods_id, ())
    )


def _apply_relaxation(
    body: BodyState,
    agent_id: int,
    delta: tuple[str, float, str],
    now: int,
) -> tuple[BodyState, float, list[dict]]:
    """@brief 经资源账本结算单笔放松需要增减，返回更新后的身体、实得数额与零或一条分录。"""
    direction, provided, cause = delta
    need = body.relaxation_need
    room = _RELAXATION.bounds_max - need if direction == SOURCE_DIRECTION else need - _RELAXATION.bounds_min
    applied = min(provided, room)
    if applied <= 0.0:
        return body, 0.0, []
    owner = f"agent:{agent_id}"
    entry = FlowEntry(_RELAXATION.resource_id, owner, direction, applied, cause, now)
    settled = ResourceLedger([_RELAXATION]).apply([entry], {(_RELAXATION.resource_id, owner): need})
    updated = body.model_copy(update={"relaxation_need": settled[(_RELAXATION.resource_id, owner)]}, deep=True)
    flow = {
        "resource": entry.resource,
        "owner": owner,
        "direction": direction,
        "amount": applied,
        "cause": cause,
    }
    return updated, applied, [flow]
