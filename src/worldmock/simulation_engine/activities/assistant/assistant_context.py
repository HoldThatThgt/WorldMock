"""@brief 实现 AssistantContextHandle 协议的个人助手子会话多源只读查询与 Fact Guard 视图。"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from worldmock.foundation.errors import BusinessRuleError
from worldmock.foundation.time.readable import iso_time, local_date
from worldmock.simulation_engine.activities.assistant.footprint_queries import query_footprints as run_footprint_query
from worldmock.simulation_engine.activities.search.search_catalog import SearchCatalogView, validate_fact_ids
from worldmock.simulation_engine.observation.memory import search as memory_search
from worldmock.simulation_engine.observation.memory.entries import agent_events
from worldmock.simulation_engine.observation.wording.guidance import query_rejection
from worldmock.simulation_engine.world.context import EngineContext
from worldmock.state.decisions.barrier import AssistantTaskSpec, SearchTaskSpec
from worldmock.state.interaction.assistant_requests import (
    InspectGoodsOffersRequest,
    QueryFootprintsRequest,
    QueryMemoriesRequest,
    SearchGoodsRequest,
    SearchPlacesRequest,
    SubmitAssistantReplyRequest,
)
from worldmock.state.interaction.requests import SearchMemoryRequest
from worldmock.state.world.world import WorldState

_LOGGER = logging.getLogger(__name__)


class AssistantContextView:
    """@brief 为个人助手子会话提供零副作用记忆查询、足迹统计、锚定城市目录检索与提交核验。"""

    def __init__(
        self,
        context: EngineContext,
        state: WorldState,
        task: AssistantTaskSpec,
        cutoff_seq: int,
    ) -> None:
        """@brief 绑定共享引擎只读上下文、世界快照、任务规格与冻结事件截止序号。"""
        self._context = context
        self._state = state
        self._task = task
        self._cutoff_seq = cutoff_seq
        self._catalog_view = SearchCatalogView(context.inputs, state, _catalog_spec_for_assistant(context, state, task))

    def query_memories(self, request: QueryMemoriesRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 在冻结事件上界只读检索人物已发布今天条目、往日回顾及可选沉淀看法。"""
        req = request if isinstance(request, QueryMemoriesRequest) else QueryMemoriesRequest.model_validate(request)
        mem_req = SearchMemoryRequest(category=req.category, time=req.time, keyword=req.keyword)
        try:
            answer = memory_search.search_memory(
                self._context, self._task.agent_id, mem_req, self._cutoff_seq, self._state.current_time,
            )
        except BusinessRuleError as error:
            return query_rejection(error)
        if req.include_views:
            views = _public_views_before_cutoff(self._context, self._task.agent_id, self._cutoff_seq)
            answer = {**answer, "views": views}
        return answer

    def query_footprints(self, request: QueryFootprintsRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 在冻结事件上界只读统计并分页查询人物客观数字足迹。"""
        req = request if isinstance(request, QueryFootprintsRequest) else QueryFootprintsRequest.model_validate(request)
        return run_footprint_query(self._context, self._task.agent_id, self._cutoff_seq, self._state.current_time, req)

    def search_goods(self, request: SearchGoodsRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 在锚定城市门店与全图线上应用目录中按条件检索候选商品。"""
        return self._catalog_view.search_goods(request)

    def inspect_goods_offers(self, request: InspectGoodsOffersRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 批量试算指定商品在当前位置或出行状态下的实时报价与营业状态。"""
        return self._catalog_view.inspect_goods_offers(request)

    def search_places(self, request: SearchPlacesRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 在锚定城市与直达异地枢纽目录中检索地点详情与实时出行方案。"""
        return self._catalog_view.search_places(request)

    def validate_submission(self, request: SubmitAssistantReplyRequest | Mapping[str, Any]) -> dict[str, Any]:
        """@brief 核验个人助手提交的解答正文及推荐商品与地点编号全部属于真实可见白名单。"""
        req = (
            request
            if isinstance(request, SubmitAssistantReplyRequest)
            else SubmitAssistantReplyRequest.model_validate(request)
        )
        bad_goods, bad_places = validate_fact_ids(
            self._context.catalog,
            None,
            req.referenced_goods_ids,
            req.referenced_place_ids,
            self._task.anchor_location_id,
        )
        if bad_goods or bad_places:
            _LOGGER.error(
                "Assistant submission contains out-of-scope or unknown ids: goods=%s places=%s",
                bad_goods,
                bad_places,
            )
            return {
                "valid": False,
                "error_code": "ASSISTANT_FACT_INVALID",
                "invalid_goods_ids": list(bad_goods),
                "invalid_place_ids": list(bad_places),
                "message": "Submitted referenced_goods_ids or referenced_place_ids are unknown or out of scope.",
            }
        return {
            "valid": True,
            "reply": req.reply,
            "referenced_goods_ids": list(req.referenced_goods_ids),
            "referenced_place_ids": list(req.referenced_place_ids),
        }


def _catalog_spec_for_assistant(
    context: EngineContext,
    state: WorldState,
    task: AssistantTaskSpec,
) -> SearchTaskSpec:
    """@brief 由个人助手任务规格派生锚定至当前或目的地城市的内部 SearchTaskSpec。"""
    anchor = context.catalog.locations[task.anchor_location_id]
    return SearchTaskSpec(
        action_id=task.action_id,
        agent_id=task.agent_id,
        activity_id=task.activity_id,
        origin_wakeup_id=task.origin_wakeup_id,
        query=task.prompt,
        prefer=None,
        scoped_app_id=None,
        current_location_id=task.anchor_location_id,
        location_name=anchor.display_name,
        opened_at_clock=iso_time(state.current_time, state.timezone),
        local_date=local_date(state.current_time, state.timezone),
        weather_label=str(task.environment_snapshot["weather"]),
        temperature_c=int(task.environment_snapshot["temperature_c"]),
        open_apps=task.open_apps,
        category_overview=dict(task.category_overview),
        turn_budget=task.turn_budget,
    )


def _public_views_before_cutoff(
    context: EngineContext,
    agent_id: int,
    cutoff_seq: int,
) -> dict[str, list[dict[str, Any]]]:
    """@brief 按截止事件序号提取本人已成功收尾沉淀的人际关系看法与事物偏好，不含内部条目标识。"""
    cached = agent_events(context.store, agent_id)
    latest_status: dict[str, str] = {}
    for event in cached.events["action_result"]:
        if event.event_seq <= cutoff_seq and event.action_id is not None:
            latest_status[event.action_id] = str(event.data.get("status") or "")
    relationships: dict[str, dict[str, Any]] = {}
    preferences: dict[str, dict[str, Any]] = {}
    for req_evt in cached.events["action_requested"]:
        if req_evt.event_seq > cutoff_seq or req_evt.data.get("tool_name") != "conclude_activity":
            continue
        if latest_status.get(req_evt.action_id or "") != "completed":
            continue
        updated_on = local_date(req_evt.occurred_at, context.config.timezone)
        for item in (req_evt.data.get("request") or {}).get("items", ()):
            for view in item.get("views", ()):
                text = str(view.get("text") or "").strip()
                subject = str(view.get("about") or "").strip()
                if not text or not subject:
                    continue
                importance = float(view.get("importance", 0.0))
                if view.get("type") == "relationship":
                    relationships[subject] = {
                        "person": subject,
                        "view": text,
                        "updated_on": updated_on,
                        "importance": importance,
                    }
                else:
                    preferences[subject] = {
                        "subject": subject,
                        "preference": text,
                        "updated_on": updated_on,
                        "importance": importance,
                    }
    return {"relationships": list(relationships.values()), "preferences": list(preferences.values())}
