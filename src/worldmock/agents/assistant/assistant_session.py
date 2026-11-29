"""@brief 异步个人助手子会话运行器：以多源只读上下文与混合式 Fact Guard 驱动通用 AgentLoop 完成问答交卷。"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from worldmock.agents.assistant.assistant_prompt import (
    assistant_system_message,
    assistant_tools,
    assistant_user_message,
)
from worldmock.agents.protocol.agent_loop import (
    AgentLoop,
    LoopCallbacks,
    LoopConfig,
    LoopStepOutcome,
    LoopToolCall,
    SubSessionEvidenceCollector,
    dispatch_tool_safely,
    submission_rejected,
    tool_message,
    validate_model_request,
    validate_single_tool_call,
)
from worldmock.agents.protocol.engine_handle import AssistantContextHandle
from worldmock.agents.protocol.life_feedback import ProtocolFeedback, host_feedback
from worldmock.configuration.model.model_registry import ResolvedModelBinding
from worldmock.state.decisions.barrier import AssistantSessionOutcome, AssistantTaskSpec
from worldmock.state.interaction.assistant_requests import (
    ASSISTANT_SESSION_MODELS,
    SubmitAssistantReplyRequest,
)
from worldmock.state.interaction.errors import ErrorItem, host_report
from worldmock.state.model.exchange import ASSISTANT_SESSION_PURPOSE

_SUBMIT_TOOL = "submit_assistant_reply"
_READ_TOOLS = frozenset(ASSISTANT_SESSION_MODELS) - {_SUBMIT_TOOL}
_BUDGET_EXHAUSTED = "Assistant session turn budget exhausted"


class AssistantSessionRunner:
    """@brief 运行隔离的个人助手子会话，产出自然语言参谋解答与经 Fact Guard 核验的推荐编号。"""

    async def run(
        self,
        task: AssistantTaskSpec,
        view: AssistantContextHandle,
        resolved: ResolvedModelBinding,
    ) -> AssistantSessionOutcome:
        """@brief 按绑定模型档思考开关运行个人助手子会话直至合法交卷或预算耗尽抛 ProtocolError。"""
        collector = SubSessionEvidenceCollector(task.action_id, task.activity_id, ASSISTANT_SESSION_PURPOSE)
        config = LoopConfig(
            scope_id=task.action_id,
            wakeup_id=task.origin_wakeup_id,
            agent_id=task.agent_id,
            call_kind="assistant",
            binding=resolved,
            start_turn=1,
            max_turns=task.turn_budget,
            allow_thinking=True,
            purpose=ASSISTANT_SESSION_PURPOSE,
            activity_id=task.activity_id,
            exhausted_message=_BUDGET_EXHAUSTED,
            prompt_cache_key=None,
        )
        callbacks = LoopCallbacks(
            turn_tools=_assistant_turn_tools,
            validate_call=validate_single_tool_call,
            validate_batch=_validate_assistant_batch,
            execute_calls=lambda calls, note: _execute_assistant_calls(calls, view),
            record_exchange=collector.record,
        )
        try:
            outcome = await AgentLoop(config, callbacks).run(
                [assistant_system_message(), assistant_user_message(task)],
            )
        except Exception as error:
            logging.error("Assistant session %s failed: %s", task.activity_id, error)
            setattr(error, "evidence_drafts", tuple(collector.drafts))
            raise
        submission: SubmitAssistantReplyRequest = outcome.payload
        return AssistantSessionOutcome(
            action_id=task.action_id,
            agent_id=task.agent_id,
            activity_id=task.activity_id,
            reply=submission.reply.strip(),
            referenced_goods_ids=tuple(submission.referenced_goods_ids),
            referenced_place_ids=tuple(submission.referenced_place_ids),
            evidence_drafts=tuple(collector.drafts),
        )


def _assistant_turn_tools(
    remaining: int,
    retry: bool,
) -> tuple[list[dict[str, Any]], dict[str, type[BaseModel]]]:
    """@brief 全程下发恒定六个个人助手工具，不在末轮或重试时删减工具列表。"""
    del remaining, retry
    return assistant_tools(), dict(ASSISTANT_SESSION_MODELS)


def _validate_assistant_batch(
    calls: Sequence[LoopToolCall],
    models: Mapping[str, type[BaseModel]],
  ) -> ProtocolFeedback | None:
    """@brief 核验个人助手批次形状：全为只读查询工具，或单独一条 submit_assistant_reply 交卷调用。"""
    reads = all(call.tool in _READ_TOOLS for call in calls)
    submit = len(calls) == 1 and calls[0].tool == _SUBMIT_TOOL
    if calls and (reads or submit):
        return None
    reason = "Submit read assistant queries together or call submit_assistant_reply alone."
    item = ErrorItem(
        ("tool_calls",), [call.tool for call in calls], "TOOL_CALL_REQUIRED",
        tuple(models), reason, "The call combination violates assistant batch rules.",
    )
    return host_feedback(host_report("TOOL_CALL_REQUIRED", reason, items=(item,)), reason)


def _execute_assistant_calls(
    calls: Sequence[LoopToolCall],
    view: AssistantContextHandle,
) -> LoopStepOutcome:
    """@brief 调度多源只读查询工具或校验 submit_assistant_reply 白名单；非法编号回传循环内纠错消息。"""
    messages: list[dict[str, Any]] = []
    for index, call in enumerate(calls):
        request = validate_model_request(ASSISTANT_SESSION_MODELS[call.tool], call.arguments)
        if call.tool == _SUBMIT_TOOL:
            verdict = dispatch_tool_safely(call.tool, index, lambda req=request: view.validate_submission(req))
            if submission_rejected(verdict):
                logging.error("Assistant submission rejected by Fact Guard: %s", verdict)
                messages.append(tool_message(call.tool_call_id, verdict))
                return LoopStepOutcome("continue", tuple(messages))
            return LoopStepOutcome("completed", payload=request)
        handler = getattr(view, call.tool)
        payload = dispatch_tool_safely(call.tool, index, lambda h=handler, req=request: h(req))
        messages.append(tool_message(call.tool_call_id, payload))
    return LoopStepOutcome("continue", tuple(messages))
