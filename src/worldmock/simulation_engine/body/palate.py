"""@brief 口味表的读写：只读换算一行到此刻；吃下一份时按这一份之前的存量定胃口结论、结算放松需要那一笔、再写行；
环境层的胃口清单与交还人物的商品行的胃口结论。

@note 规则与数值只在 exchange_engine/commerce/taste.py 与 definitions/constants.py
      （docs/design/02-exchange-engine.md「吃腻与吃顺口」）；本模块只把人物状态里的口味表与人设档位交给它们。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from worldmock.configuration.inputs.models import PsychologyDrivesConfig
from worldmock.exchange_engine.commerce.taste import (
    TasteStocks, decayed_stocks, fed_stocks, palate_relaxation, palate_verdict, taste_feeling)
from worldmock.exchange_engine.definitions.body_constants import RESOURCE_METAS
from worldmock.exchange_engine.definitions.constants import (
    TASTE_ITEM_COEFFICIENT, TASTE_STORE_COEFFICIENT, TASTE_UNRATED_QUALITY)
from worldmock.exchange_engine.definitions.types import FOOD_GOODS_CATEGORIES, GoodsQuality, PalateVerdict, ReliefLevel
from worldmock.exchange_engine.ledger.ledger import ResourceLedger
from worldmock.exchange_engine.ledger.ledger_models import SOURCE_DIRECTION, FlowEntry
from worldmock.resource_engine.catalog.models import Catalog
from worldmock.state.observation.labels import PALATE_LIST_LIMIT
from worldmock.state.world.agent import AgentState, BodyState, TasteRow, TasteTable

#: 胃口那一笔放松需要分录的原因。
PALATE_CAUSE = "palate:verdict"
#: 放松需要的资源元信息：这一笔只动它，到 1 或 0 为止取它的上下界。
_RELAXATION = RESOURCE_METAS["relaxation_need"]
#: 口味表里没有行（尚未尝过）时的两个存量。
_UNTASTED = TasteStocks(0.0, 0.0)

@dataclass(frozen=True, slots=True)
class Portion:
    """@brief 吃下去的一份：记在口味表哪一行、卖出商铺与品质。"""

    #: 这一份那一行所在的映射：商品行 "goods" 或供餐的事那一行 "contents"。
    kind: Literal["goods", "contents"]
    #: 那一行的键：商品身份或内容身份。
    key: str
    #: 实际卖出商铺的地点身份；驿站取件、即时到账与供餐的事为 None，不写商铺行。
    store_id: str | None
    #: 这一份的品质；驿站取件、即时到账与供餐的事为 None，按 TASTE_UNRATED_QUALITY 计。
    quality: GoodsQuality | None

@dataclass(frozen=True, slots=True)
class _Standing:
    """@brief 环境层清单的一个候选：显示名称与换算到此刻的两个存量。"""

    name: str
    stocks: TasteStocks

def stocks_at(row: TasteRow | None, now: int) -> TasteStocks:
    """@brief 只读换算：口味表一行在 now 这一刻的两个存量，不写回；没有行（尚未尝过）时两者都是 0。"""
    if row is None:
        return _UNTASTED
    return decayed_stocks(TasteStocks(row.fatigue_stock, row.habit_stock), now - row.last_eaten_at)

def settle_portion(agent: AgentState, drives: PsychologyDrivesConfig, portion: Portion,
                   now: int) -> tuple[AgentState, dict | None, list[dict]]:
    """@brief 吃下一份：按吃之前的存量定结论，结算放松需要那一笔，再把这一份写进那样东西与卖出商铺两行。

    @param agent 已结算这一份原有效果（热量、饮料缓解或完成效果）之后的人物。
    @param drives 这位人物声明的心理驱力配置，读重样厌倦度与熟店依恋度两档。
    @param portion 这一份记在哪一行、卖出商铺与品质。
    @param now 吃下的这一秒（UTC 纪元秒），也是写下的行的上次进食时刻。
    @return （新人物，胃口结论证据或 None，零条或一条放松需要分录字典）。
    """
    table = agent.taste_table
    rows = getattr(table, portion.kind)
    item = stocks_at(rows.get(portion.key), now)
    store = None if portion.store_id is None else stocks_at(table.stores.get(portion.store_id), now)
    quality = TASTE_UNRATED_QUALITY if portion.quality is None else portion.quality
    verdict = palate_verdict(item, store, quality)
    body, evidence, flows = _settle_relaxation(agent.body, verdict, agent.agent_id, now)
    levels = (drives.repeat_fatigue, drives.familiar_attachment)
    update = {portion.kind: {**rows, portion.key: _fed_row(item, TASTE_ITEM_COEFFICIENT, levels, quality, now)}}
    if store is not None:
        update["stores"] = {**table.stores,
                            portion.store_id: _fed_row(store, TASTE_STORE_COEFFICIENT, levels, quality, now)}
    fed = agent.model_copy(update={"body": body, "taste_table": table.model_copy(update=update)}, deep=True)
    return fed, evidence, flows

def palate_lists(agent: AgentState, catalog: Catalog, now: int) -> dict[str, list[str]]:
    """@brief 环境层的胃口：最近吃腻的与常吃顺口的名称清单，各至多 PALATE_LIST_LIMIT 个；只读换算，不写口味表。"""
    rows = _standing_rows(agent.taste_table, catalog, now)
    fatigued = [row for row in rows if taste_feeling(row.stocks) == "fatigued"]
    familiar = [row for row in rows if taste_feeling(row.stocks) == "familiar"]
    return {"fatigued": _ranked(fatigued, lambda row: row.stocks.fatigue),
            "familiar": _ranked(familiar, lambda row: row.stocks.habit)}

def goods_palate(agent: AgentState, catalog: Catalog, row: Mapping[str, Any], now: int) -> str | None:
    """@brief 交还人物的一行商品的胃口结论（只读）：只判断食品、零食、饮料与食材包；依次取商品腻、这一行的店腻、
    商品顺口、口味表里没有这件商品，都不成立为 None。"""
    goods_id, store_id = row["goods_id"], row["store_id"]
    if row["category"] not in FOOD_GOODS_CATEGORIES and goods_id not in catalog.kit_goods():
        return None
    table = agent.taste_table
    feeling = taste_feeling(stocks_at(table.goods.get(goods_id), now))
    if feeling == "fatigued":
        return "fatigued"
    if store_id is not None and taste_feeling(stocks_at(table.stores.get(store_id), now)) == "fatigued":
        return "store_fatigued"
    if feeling == "familiar":
        return "familiar"
    return "untried" if goods_id not in table.goods else None

def _fed_row(before: TasteStocks, coefficient: float, levels: tuple[ReliefLevel, ReliefLevel],
             quality: GoodsQuality, now: int) -> TasteRow:
    """@brief 这一行加上这一份之后的新行，上次进食时刻是 now。"""
    fed = fed_stocks(before, coefficient, levels[0], levels[1], quality)
    return TasteRow(fatigue_stock=fed.fatigue, habit_stock=fed.habit, last_eaten_at=now)

def _settle_relaxation(body: BodyState, verdict: PalateVerdict | None, agent_id: int,
                       now: int) -> tuple[BodyState, dict | None, list[dict]]:
    """@brief 结论对应的放松需要一笔：腻加、顺口减，到 1 或 0 为止；实得为 0 时证据照写、没有分录。"""
    if verdict is None:
        return body, None, []
    direction, provided = palate_relaxation(verdict)
    need = body.relaxation_need
    room = _RELAXATION.bounds_max - need if direction == SOURCE_DIRECTION else need - _RELAXATION.bounds_min
    applied = min(provided, room)
    evidence = {"verdict": verdict, "provided": provided, "applied": applied}
    if not applied:
        return body, evidence, []
    owner = f"agent:{agent_id}"
    entry = FlowEntry(_RELAXATION.resource_id, owner, direction, applied, PALATE_CAUSE, now)
    settled = ResourceLedger([_RELAXATION]).apply([entry], {(_RELAXATION.resource_id, owner): need})
    changed = body.model_copy(update={"relaxation_need": settled[(_RELAXATION.resource_id, owner)]}, deep=True)
    flow = {"resource": entry.resource, "owner": owner, "direction": direction, "amount": applied,
            "cause": PALATE_CAUSE}
    return changed, evidence, [flow]

def _standing_rows(table: TasteTable, catalog: Catalog, now: int) -> list[_Standing]:
    """@brief 口味表全部行换算到此刻并取名称：依次商品行、供餐的事那一行、商铺行，每类按行键升序。"""
    rows = [_Standing(catalog.goods[key].name, stocks_at(row, now)) for key, row in sorted(table.goods.items())]
    rows += [_Standing(catalog.contents[key].title, stocks_at(row, now))
             for key, row in sorted(table.contents.items())]
    rows += [_Standing(catalog.locations[key].display_name, stocks_at(row, now))
             for key, row in sorted(table.stores.items())]
    return rows

def _ranked(rows: list[_Standing], stock: Callable[[_Standing], float]) -> list[str]:
    """@brief 按这张清单的存量从大到小、再按名称码点序排（稳定排序保留行类与行键的先后），取前 PALATE_LIST_LIMIT 个名称。"""
    ordered = sorted(rows, key=lambda row: (-stock(row), row.name))
    return [row.name for row in ordered[:PALATE_LIST_LIMIT]]
