"""@brief 异步搜索子会话运行器：以隔离上下文和 Fact Guard 白名单驱动通用 AgentLoop 完成搜索交卷。"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from worldmock.agents.protocol.agent_loop import (
    AgentLoop,
    LoopCallbacks,
    LoopConfig,
    LoopStepOutcome,
    LoopToolCall,
    SubSessionEvidenceCollector,
    build_tool_schema,
    dispatch_tool_safely,
    submission_rejected,
    tool_message,
    validate_model_request,
    validate_single_tool_call,
)
from worldmock.agents.protocol.engine_handle import SearchCatalogHandle
from worldmock.agents.protocol.life_feedback import ProtocolFeedback, host_feedback
from worldmock.agents.search.search_prompt import (
    SEARCH_TOOL_DESCRIPTIONS,
    search_system_message,
    search_user_message,
)
from worldmock.configuration.model.model_registry import ResolvedModelBinding
from worldmock.state.decisions.barrier import SearchSessionOutcome, SearchTaskSpec
from worldmock.state.interaction.errors import ErrorItem, host_report
from worldmock.state.interaction.search_requests import SEARCH_SESSION_MODELS, SubmitSearchResultsRequest
from worldmock.state.model.exchange import SEARCH_SESSION_PURPOSE

_SUBMIT_TOOL = "submit_search_results"
_READ_TOOLS = frozenset({"search_goods", "inspect_goods_offers", "search_places"})
_BUDGET_EXHAUSTED = "Search session turn budget exhausted"


class SearchSessionRunner:
    """@brief 运行隔离的 LLM Search Session，产出经 Fact Guard 验证的商品与地点编号清单。"""

    async def run(
        self,
        task: SearchTaskSpec,
        catalog: SearchCatalogHandle,
        resolved: ResolvedModelBinding,
    ) -> SearchSessionOutcome:
        """@brief 按绑定模型档思考开关执行搜索子会话直至合法交卷或预算耗尽抛 ProtocolError。"""
        collector = SubSessionEvidenceCollector(task.action_id, task.activity_id, SEARCH_SESSION_PURPOSE)
        config = LoopConfig(
            scope_id=task.action_id,
            wakeup_id=task.origin_wakeup_id,
            agent_id=task.agent_id,
            call_kind="search",
            binding=resolved,
            start_turn=1,
            max_turns=task.turn_budget,
            purpose=SEARCH_SESSION_PURPOSE,
            activity_id=task.activity_id,
            exhausted_message=_BUDGET_EXHAUSTED,
        )
        callbacks = LoopCallbacks(
            turn_tools=_search_turn_tools,
            validate_call=validate_single_tool_call,
            validate_batch=_validate_search_batch,
            execute_calls=lambda calls, note, remaining_turns: _execute_search_calls(calls, catalog, remaining_turns),
            record_exchange=collector.record,
        )
        try:
            outcome = await AgentLoop(config, callbacks).run([search_system_message(), search_user_message(task)])
        except Exception as error:
            logging.error("Search session %s failed: %s", task.activity_id, error)
            setattr(error, "evidence_drafts", tuple(collector.drafts))
            raise
        submission: SubmitSearchResultsRequest = outcome.payload
        return SearchSessionOutcome(
            action_id=task.action_id,
            agent_id=task.agent_id,
            activity_id=task.activity_id,
            goods_ids=tuple(submission.goods_ids),
            place_ids=tuple(submission.place_ids),
            summary=submission.summary.strip(),
            evidence_drafts=tuple(collector.drafts),
        )


def _search_turn_tools(remaining: int, retry: bool) -> tuple[list[dict[str, Any]], dict[str, type[BaseModel]]]:
    """@brief 全程下发恒定四个搜索工具，不在末轮或重试时删减工具列表。"""
    del remaining, retry
    models = dict(SEARCH_SESSION_MODELS)
    schemas = [build_tool_schema(name, SEARCH_TOOL_DESCRIPTIONS[name], model) for name, model in models.items()]
    return schemas, models


def _validate_search_batch(
    calls: Sequence[LoopToolCall],
    models: Mapping[str, type[BaseModel]],
) -> ProtocolFeedback | None:
    """@brief 核验搜索批次形状：一组只读查询，或单独一条 submit_search_results 交卷调用。"""
    reads = all(call.tool in _READ_TOOLS for call in calls)
    submit = len(calls) == 1 and calls[0].tool == _SUBMIT_TOOL
    if calls and (reads or submit):
        return None
    reason = "Submit read search queries together or call submit_search_results alone."
    item = ErrorItem(("tool_calls",), [call.tool for call in calls], "TOOL_CALL_REQUIRED",
                     tuple(models), reason, "The call combination violates search batch rules.")
    return host_feedback(host_report("TOOL_CALL_REQUIRED", reason, items=(item,)), reason)


def _with_turn_budget_hint(payload: Mapping[str, Any], remaining_turns: int) -> dict[str, Any]:
    """@brief 在只读查询工具回执字典末尾附加剩余回合数，仅剩最后一轮时标记必须收尾交卷。"""
    enriched = {**payload, "remaining_turns": remaining_turns}
    if remaining_turns == 1:
        enriched["wrap_up_required"] = True
    return enriched


def _execute_search_calls(
    calls: Sequence[LoopToolCall],
    catalog: SearchCatalogHandle,
    remaining_turns: int,
) -> LoopStepOutcome:
    """@brief 调度只读目录工具或校验 submit_search_results 白名单；非法 ID 返回循环内纠错消息。"""
    messages: list[dict[str, Any]] = []
    for index, call in enumerate(calls):
        request = validate_model_request(SEARCH_SESSION_MODELS[call.tool], call.arguments)
        if call.tool == _SUBMIT_TOOL:
            verdict = dispatch_tool_safely(call.tool, index, lambda req=request: catalog.validate_submission(req))
            if submission_rejected(verdict):
                logging.error("Search submission rejected by Fact Guard: %s", verdict)
                messages.append(tool_message(call.tool_call_id, verdict))
                return LoopStepOutcome("continue", tuple(messages))
            return LoopStepOutcome("completed", payload=request)
        handler = getattr(catalog, call.tool)
        payload = dispatch_tool_safely(call.tool, index, lambda h=handler, req=request: h(req))
        messages.append(tool_message(call.tool_call_id, _with_turn_budget_hint(payload, remaining_turns)))
    return LoopStepOutcome("continue", tuple(messages))
