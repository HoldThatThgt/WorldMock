"""@brief 跨唤醒与跨午夜持久化的个人助手应用多轮会话滑窗状态模型。"""

from __future__ import annotations

from pydantic import Field, field_validator, model_validator

from worldmock.state.decisions.suspended import StateModel
from worldmock.state.interaction.assistant_requests import (
    ASSISTANT_REFERENCED_IDS_MAX,
    validate_assistant_reply,
)
from worldmock.state.interaction.requests import ASSISTANT_PROMPT_MAX_CHARS
from worldmock.state.interaction.search_requests import validate_distinct_ids
from worldmock.state.logging import _LOGGER

#: 单个个人助手应用活跃上下文保留的最大已完成问答轮数。
MAX_ASSISTANT_THREAD_TURNS = 12

__all__ = [
    "AssistantThreadState",
    "AssistantTurnRecord",
    "MAX_ASSISTANT_THREAD_TURNS",
]


def _validate_turn_prompt(value: str) -> str:
    """@brief 校验会话历史中保存的数字人提问非空白且去掉首尾空白不超过 1000 字。"""
    stripped = value.strip()
    if not stripped or len(stripped) > ASSISTANT_PROMPT_MAX_CHARS:
        _LOGGER.error("AssistantTurnRecord prompt is blank or exceeds %d chars", ASSISTANT_PROMPT_MAX_CHARS)
        raise ValueError(f"prompt must be non-blank and within {ASSISTANT_PROMPT_MAX_CHARS} characters")
    return value


def _validate_turn_ids(values: tuple[str, ...], label: str) -> tuple[str, ...]:
    """@brief 校验会话轮次记录引用的商品或地点标识非空白、无重复且不超过 10 项。"""
    if any(not isinstance(item, str) or not item.strip() for item in values):
        _LOGGER.error("AssistantTurnRecord %s contains blank identifier", label)
        raise ValueError(f"{label} must contain non-blank identifiers")
    validate_distinct_ids(list(values), 0, ASSISTANT_REFERENCED_IDS_MAX, label)
    return values


class AssistantTurnRecord(StateModel):
    """@brief 个人助手应用会话内已完成的一轮问答与核验引用记录。"""

    #: 当前会话内单调递增轮次号（从 1 开始）。
    turn_index: int = Field(strict=True, ge=1)
    #: 数字人发起本次提问的世界时钟（UTC 纪元秒）。
    asked_at: int = Field(strict=True, ge=0)
    #: 个人助手完成回复的世界时钟（UTC 纪元秒）。
    answered_at: int = Field(strict=True, ge=0)
    #: 数字人提问或追问原文。
    prompt: str = Field(min_length=1)
    #: 个人助手自然语言解答正文。
    reply: str = Field(min_length=1)
    #: 本轮经事实守卫核验的商品标识元组（至多 10 项且互不重复）。
    referenced_goods_ids: tuple[str, ...] = ()
    #: 本轮经事实守卫核验的地点标识元组（至多 10 项且互不重复）。
    referenced_place_ids: tuple[str, ...] = ()

    @field_validator("prompt")
    @classmethod
    def validate_prompt(cls, value: str) -> str:
        """@brief 单行委托核验提问文本长度与非空白。"""
        return _validate_turn_prompt(value)

    @field_validator("reply")
    @classmethod
    def validate_reply(cls, value: str) -> str:
        """@brief 单行委托核验解答正文长度、非空白与无十六进制串。"""
        return validate_assistant_reply(value)

    @field_validator("referenced_goods_ids")
    @classmethod
    def validate_goods_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """@brief 单行委托核验推荐商品标识元组。"""
        return _validate_turn_ids(value, "referenced_goods_ids")

    @field_validator("referenced_place_ids")
    @classmethod
    def validate_place_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """@brief 单行委托核验推荐地点标识元组。"""
        return _validate_turn_ids(value, "referenced_place_ids")

    @model_validator(mode="after")
    def validate_turn_timestamps(self) -> AssistantTurnRecord:
        """@brief 核验回复完成时刻不早于提问发起时刻。"""
        if self.answered_at < self.asked_at:
            _LOGGER.error(
                "AssistantTurnRecord answered_at %d precedes asked_at %d", self.answered_at, self.asked_at,
            )
            raise ValueError("answered_at must not be before asked_at")
        return self


class AssistantThreadState(StateModel):
    """@brief 单个个人助手应用的持久化会话元数据与最近 12 轮问答滑窗状态。"""

    #: 所属个人助手应用标识。
    app_id: str = Field(min_length=1, pattern=r"\S")
    #: 确定性非十六进制会话标识。
    thread_id: str = Field(min_length=1, pattern=r"\S")
    #: 当前会话创建或最近一次重置时刻（UTC 纪元秒）。
    created_at: int = Field(strict=True, ge=0)
    #: 最近一次变更时刻（UTC 纪元秒）。
    updated_at: int = Field(strict=True, ge=0)
    #: 当前会话累计已完成总轮数（超出 12 轮滑窗淘汰旧轮后仍单调递增）。
    turn_count: int = Field(default=0, strict=True, ge=0)
    #: 最近至多 12 轮已完成问答记录。
    turns: tuple[AssistantTurnRecord, ...] = ()

    @model_validator(mode="after")
    def validate_thread_invariants(self) -> AssistantThreadState:
        """@brief 核验时间戳顺序、滑窗长度上界以及轮次号与累计总轮数严格连续对齐。"""
        if self.updated_at < self.created_at:
            _LOGGER.error(
                "AssistantThreadState updated_at %d precedes created_at %d",
                self.updated_at,
                self.created_at,
            )
            raise ValueError("updated_at must not be before created_at")
        expected_len = min(self.turn_count, MAX_ASSISTANT_THREAD_TURNS)
        if len(self.turns) != expected_len:
            _LOGGER.error(
                "AssistantThreadState turns length %d disagrees with turn_count %d",
                len(self.turns),
                self.turn_count,
            )
            raise ValueError("turns length must equal min(turn_count, 12)")
        if self.turns:
            if any(curr.turn_index != prev.turn_index + 1 for prev, curr in zip(self.turns, self.turns[1:])):
                _LOGGER.error("AssistantThreadState turns are not strictly consecutive")
                raise ValueError("turns must have strictly consecutive turn_index")
            if self.turns[-1].turn_index != self.turn_count:
                _LOGGER.error(
                    "AssistantThreadState last turn_index %d != turn_count %d",
                    self.turns[-1].turn_index,
                    self.turn_count,
                )
                raise ValueError("last turn_index must equal turn_count")
        return self
