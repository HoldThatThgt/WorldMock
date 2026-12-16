"""@brief 按需内容过滤隔离运行器：Reroll 批次循环、协议纠错重试、Fact Guard 闭集核验与证据草稿采集。"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from pydantic import ValidationError

from worldmock.agents.content_filter.filter_prompt import (
    CONTENT_FILTER_SYSTEM_PROMPT,
    content_filter_tool_definition,
    filter_user_payload,
)
from worldmock.agents.protocol.agent_loop import _raw_response_dict
from worldmock.configuration.model.model_client import collect_transport_attempts
from worldmock.configuration.model.model_registry import ResolvedModelBinding
from worldmock.foundation.errors import ProtocolError
from worldmock.foundation.model_feedback import correction_message, schema_feedback, tool_arguments
from worldmock.recording_engine.events.models import EventDraft
from worldmock.state.decisions.content_filter import (
    ContentFilterCandidate,
    ContentFilterOutcome,
    ContentFilterTaskSpec,
)
from worldmock.state.interaction.content_filter_requests import (
    CONTENT_FILTER_TOOL,
    SubmitContentFilterRequest,
)
from worldmock.state.model.exchange import CONTENT_FILTER_PURPOSE

_LOGGER = logging.getLogger(__name__)
#: 校验失败附回重试时的固定英文修正指令。
_CORRECTION_INSTRUCTION = (
    "Return a complete new submit_content_filter tool call using the unchanged schema "
    "and only content_id values present in the current candidates batch."
)
#: 无候选批次时返回的默认空结果中文说明。
_NO_CANDIDATES_REASON = "当前没有可供筛选的候选内容。"


class _ContentFilterOutputError(ValueError):
    """@brief 单次内容过滤模型输出未通过四道关口校验时抛出的可重试异常。"""


@dataclass(frozen=True, slots=True)
class _AttemptContext:
    """@brief 单次批次尝试的过滤任务归属、确定性调用标识与配对请求事件标识。"""

    #: 当前按需内容过滤任务规格。
    task: ContentFilterTaskSpec
    #: 确定性模型调用标识。
    call_id: str
    #: 当前批次内的协议重试序号（1 起）。
    attempt: int
    #: 配对 model_request 草稿的唯一事件标识。
    request_event_id: str


@dataclass(frozen=True, slots=True)
class _ResponseRecord:
    """@brief 单次内容过滤模型响应或服务失败的证据载荷封装。"""

    #: 确定性模型调用标识。
    call_id: str
    #: 当前批次内的协议重试序号（1 起）。
    attempt: int
    #: 配对 model_request 草稿的唯一事件标识。
    request_event_id: str
    #: 证据记录阶段：正常响应或服务失败。
    phase: Literal["response", "failure"]
    #: 序列化后的提供商原始响应字典；服务失败时为 None。
    response: dict[str, Any] | None
    #: 英文校验或失败原因；通过校验时为 None。
    error: str | None
    #: 本次调用期间采集的底层传输重试记录元组。
    transport_attempts: tuple[dict[str, Any], ...] = ()


class ContentFilterRunner:
    """@brief 无状态轻量内容过滤运行器：在隔离短上下文内执行 Recall-K 批次过滤与 Reroll。"""

    async def run(
        self,
        task: ContentFilterTaskSpec,
        binding: ResolvedModelBinding,
    ) -> ContentFilterOutcome:
        """@brief 按批次顺序调用内容过滤模型并在整批淘汰时重抽，返回经闭集核验的过滤结论与证据草稿。

        @param task 待过滤的 app_push 或 interact 内容过滤任务规格
        @param binding content_filter 阶段解析出的只读模型绑定
        @return 包含过滤模式、闭集内容标识与全部占位时间戳证据草稿的 ContentFilterOutcome
        """
        drafts: list[EventDraft] = []
        last_reason = _NO_CANDIDATES_REASON
        last_batch_index = 0
        for batch_index, _ in enumerate(task.candidate_batches):
            decision = await self._run_batch(task, binding, batch_index, drafts)
            last_reason = decision.reason.strip()
            last_batch_index = batch_index
            if decision.mode != "empty":
                return ContentFilterOutcome(
                    task_key=task.task_key,
                    channel=task.channel,
                    agent_id=task.agent_id,
                    app_id=task.app_id,
                    mode=decision.mode,
                    selected_ids=tuple(decision.selected_ids),
                    reason=last_reason,
                    batch_index=batch_index,
                    evidence_drafts=tuple(drafts),
                )
        return ContentFilterOutcome(
            task_key=task.task_key,
            channel=task.channel,
            agent_id=task.agent_id,
            app_id=task.app_id,
            mode="empty",
            selected_ids=(),
            reason=last_reason,
            batch_index=last_batch_index,
            evidence_drafts=tuple(drafts),
        )

    async def _run_batch(
        self,
        task: ContentFilterTaskSpec,
        binding: ResolvedModelBinding,
        batch_index: int,
        drafts: list[EventDraft],
    ) -> SubmitContentFilterRequest:
        """@brief 对单个粗召回批次执行模型调用、四道关口校验与协议纠错重试，耗尽后附草稿抛 ProtocolError。"""
        base_request = _build_wire_request(task, binding, batch_index)
        wire_request = base_request
        batch = task.candidate_batches[batch_index]
        max_retries = binding.profile.content_filter_validation_max_retries
        last_error: Exception | None = None
        for attempt in range(1, max_retries + 2):
            call_id = _call_id(task, batch_index, attempt)
            req_draft = _request_draft(task, call_id, attempt, wire_request)
            drafts.append(req_draft)
            ctx = _AttemptContext(task, call_id, attempt, req_draft.event_id)
            raw, transport_attempts = await _invoke_model(binding, wire_request, ctx, drafts)
            raw_dict = _raw_response_dict(raw)
            try:
                decision = self._validate_decision(task, batch, raw_dict)
            except _ContentFilterOutputError as error:
                _LOGGER.error(
                    "Content filter validation rejected %s attempt %d: %s",
                    call_id, attempt, error,
                )
                last_error = error
                drafts.append(_response_draft(task, _ResponseRecord(
                    call_id, attempt, req_draft.event_id, "response",
                    raw_dict, str(error), transport_attempts,
                )))
                wire_request = _correction_request(base_request, raw_dict, error)
                continue
            drafts.append(_response_draft(task, _ResponseRecord(
                call_id, attempt, req_draft.event_id, "response",
                raw_dict, None, transport_attempts,
            )))
            return decision
        _LOGGER.error(
            "Content filter validation retries exhausted for %s batch %d after %d attempts",
            task.task_key, batch_index, max_retries + 1,
        )
        exhausted = ProtocolError("Content filter output validation retries exhausted")
        setattr(exhausted, "evidence_drafts", tuple(drafts))
        raise exhausted from last_error

    def _validate_decision(
        self,
        task: ContentFilterTaskSpec,
        batch: Sequence[ContentFilterCandidate],
        raw_dict: Mapping[str, Any],
    ) -> SubmitContentFilterRequest:
        """@brief 执行内容过滤响应的四道关口核验：工具提取、严格参数模型、Fact Guard 闭集与通道模式一致性。"""
        choices = raw_dict.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], Mapping):
            _LOGGER.error("Content filter response does not contain exactly one choice")
            raise _ContentFilterOutputError("response must contain exactly one choice")
        message = choices[0].get("message")
        calls = message.get("tool_calls") if isinstance(message, Mapping) else None
        arguments = tool_arguments(calls, CONTENT_FILTER_TOOL, _ContentFilterOutputError)
        try:
            decision = SubmitContentFilterRequest.model_validate_json(arguments, strict=True)
        except ValidationError as error:
            feedback = schema_feedback(error, CONTENT_FILTER_TOOL)
            _LOGGER.error("Content filter arguments failed schema validation: %s", feedback)
            raise _ContentFilterOutputError(feedback) from error
        allowed_ids = {candidate.content_id for candidate in batch}
        unknown_ids = [cid for cid in decision.selected_ids if cid not in allowed_ids]
        if unknown_ids:
            reason = f"selected_ids contains content_id outside the current batch: {unknown_ids}"
            _LOGGER.error("Content filter Fact Guard rejected out-of-batch content ids: %s", unknown_ids)
            raise _ContentFilterOutputError(reason)
        _check_channel_mode(task, decision)
        return decision


def _call_id(task: ContentFilterTaskSpec, batch_index: int, attempt: int) -> str:
    """@brief 按 interact 与 app_push 通道生成确定性的内容过滤调用标识。"""
    prefix = task.action_id if task.channel == "interact" else task.scheduled_id
    return f"{prefix}:content-filter:b{batch_index}:attempt:{attempt}"


def _build_wire_request(
    task: ContentFilterTaskSpec,
    binding: ResolvedModelBinding,
    batch_index: int,
) -> dict[str, Any]:
    """@brief 构造满足 REQUEST_KEYS 六键约束的隔离过滤请求，绝不写入 prompt_cache_key。"""
    payload = filter_user_payload(task, batch_index)
    encoded_user = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    thinking_on = binding.profile.thinking
    return {
        "model": binding.profile.requested_model,
        "messages": [
            {"role": "system", "content": CONTENT_FILTER_SYSTEM_PROMPT},
            {"role": "user", "content": encoded_user},
        ],
        "tools": [content_filter_tool_definition()],
        "tool_choice": "auto" if thinking_on else "required",
        "max_tokens": binding.effective_max_tokens,
        "extra_body": {"thinking": {"type": "enabled" if thinking_on else "disabled"}},
    }


def _correction_request(
    base_request: Mapping[str, Any],
    raw_dict: Mapping[str, Any],
    error: Exception,
) -> dict[str, Any]:
    """@brief 在原始批次请求后附上前次非法响应与英文修正消息用于本批重试。"""
    feedback_msg = correction_message(raw_dict, error, _CORRECTION_INSTRUCTION)
    corrected = copy.deepcopy(dict(base_request))
    corrected["messages"] = [*corrected["messages"], feedback_msg]
    return corrected


def _check_channel_mode(task: ContentFilterTaskSpec, decision: SubmitContentFilterRequest) -> None:
    """@brief 核验返回模式与通道及意图约束严格一致：app_push 仅许 push/empty，有明确 intent 时严禁 browse。"""
    if task.channel == "app_push" and decision.mode not in ("push", "empty"):
        reason = f"mode must be 'push' or 'empty' for channel app_push, got {decision.mode!r}"
        _LOGGER.error("Content filter channel/mode mismatch: %s", reason)
        raise _ContentFilterOutputError(reason)
    if task.channel == "interact":
        if decision.mode not in ("single", "browse", "empty"):
            reason = f"mode must be 'single', 'browse', or 'empty' for channel interact, got {decision.mode!r}"
            _LOGGER.error("Content filter channel/mode mismatch: %s", reason)
            raise _ContentFilterOutputError(reason)
        if task.intent is not None and decision.mode == "browse":
            reason = "mode must be 'single' or 'empty' when interact specifies a non-null intent"
            _LOGGER.error("Content filter channel/mode mismatch: %s", reason)
            raise _ContentFilterOutputError(reason)


async def _invoke_model(
    binding: ResolvedModelBinding,
    wire_request: Mapping[str, Any],
    ctx: _AttemptContext,
    drafts: list[EventDraft],
) -> tuple[Any, tuple[dict[str, Any], ...]]:
    """@brief 在传输重试采集上下文中异步调用模型；服务异常时记英文日志、写 failure 草稿并附草稿原样上抛。"""
    with collect_transport_attempts() as collected:
        try:
            raw = await binding.client.call(wire_request)
        except Exception as error:
            _LOGGER.error("Content filter model call %s failed: %s", ctx.call_id, type(error).__name__)
            drafts.append(_response_draft(ctx.task, _ResponseRecord(
                ctx.call_id, ctx.attempt, ctx.request_event_id, "failure",
                None, repr(error), tuple(collected),
            )))
            setattr(error, "evidence_drafts", tuple(drafts))
            raise
    return raw, tuple(collected)


def _request_draft(
    task: ContentFilterTaskSpec,
    call_id: str,
    attempt: int,
    wire_request: Mapping[str, Any],
) -> EventDraft:
    """@brief 构造 occurred_at 恒为占位 0 的内容过滤 model_request 事件草稿。"""
    return EventDraft(
        event_id=uuid4().hex,
        event_type="model_request",
        occurred_at=0,
        agent_id=task.agent_id,
        wakeup_id=task.wakeup_id,
        action_id=task.action_id,
        activity_id=None,
        caused_by=[],
        visibility="system",
        source_kind="model",
        data={
            "phase": "request",
            "purpose": CONTENT_FILTER_PURPOSE,
            "call_id": call_id,
            "attempt": attempt,
            "request": copy.deepcopy(dict(wire_request)),
            "response": None,
            "error": None,
        },
    )


def _response_draft(task: ContentFilterTaskSpec, record: _ResponseRecord) -> EventDraft:
    """@brief 构造 occurred_at 恒为占位 0 的内容过滤 model_response 或 failure 事件草稿。"""
    data: dict[str, Any] = {
        "phase": record.phase,
        "purpose": CONTENT_FILTER_PURPOSE,
        "call_id": record.call_id,
        "attempt": record.attempt,
        "request": None,
        "response": record.response,
        "error": record.error,
    }
    if record.transport_attempts:
        data["transport_attempts"] = [dict(item) for item in record.transport_attempts]
    return EventDraft(
        event_id=uuid4().hex,
        event_type="model_response",
        occurred_at=0,
        agent_id=task.agent_id,
        wakeup_id=task.wakeup_id,
        action_id=task.action_id,
        activity_id=None,
        caused_by=[record.request_event_id],
        visibility="system",
        source_kind="model",
        data=data,
    )
