"""@brief 按需内容过滤子会话唯一工具的严格请求模型与本地校验（纯 FOUNDATION）。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import Field, model_validator

from worldmock.exchange_engine.definitions.constants import CONTENT_FILTER_QUEUE_MAX_ITEMS
from worldmock.state.interaction.schema import ToolRequestModel
from worldmock.state.logging import _LOGGER

__all__ = [
    "CONTENT_FILTER_MODELS",
    "CONTENT_FILTER_TOOL",
    "SubmitContentFilterRequest",
    "validate_content_filter_selection",
]

#: 内容过滤子会话提交筛选结论的唯一工具名称。
CONTENT_FILTER_TOOL = "submit_content_filter"


def validate_content_filter_selection(mode: str, selected_ids: Sequence[str]) -> None:
    """@brief 单源核验内容过滤筛选结果无重复标识，且条目数量与所选模式严格一致。

    @param mode 内容过滤模式（push、single、browse 或 empty）
    @param selected_ids 筛选输出的内容标识序列
    """
    if len(set(selected_ids)) != len(selected_ids):
        _LOGGER.error("Content filter selected_ids contains duplicate entries")
        raise ValueError("selected_ids must not contain duplicates")
    if mode == "empty" and selected_ids:
        _LOGGER.error("Content filter mode empty received non-empty selected_ids")
        raise ValueError("selected_ids must be empty when mode is empty")
    if mode in ("push", "single") and len(selected_ids) != 1:
        _LOGGER.error("Content filter mode %s requires exactly one selected_id", mode)
        raise ValueError(f"selected_ids must contain exactly one item when mode is {mode}")
    if mode == "browse" and not 1 <= len(selected_ids) <= CONTENT_FILTER_QUEUE_MAX_ITEMS:
        _LOGGER.error(
            "Content filter mode browse requires 1 to %d selected_ids, got %d",
            CONTENT_FILTER_QUEUE_MAX_ITEMS,
            len(selected_ids),
        )
        raise ValueError(
            f"selected_ids must contain 1 to {CONTENT_FILTER_QUEUE_MAX_ITEMS} items when mode is browse"
        )


class SubmitContentFilterRequest(ToolRequestModel):
    """@brief 提交本批通过筛选的内容标识列表、播放模式结论与简短中文说明。"""

    #: 本批通过筛选并按顺序输出的内容标识列表。
    selected_ids: list[Annotated[str, Field(pattern=r"\S")]] = Field(
        description="本批通过筛选并按顺序输出的内容标识列表，没有合格条目时写空列表。"
    )
    #: 本次筛选的模式结论（push、single、browse 或 empty）。
    mode: Literal["push", "single", "browse", "empty"] = Field(
        description="本次筛选的模式结论：推送单条、单次打开、顺播短队列或本批无合格内容。"
    )
    #: 用简短中文说明筛选或淘汰的主要依据。
    reason: Annotated[str, Field(pattern=r"\S")] = Field(
        description="用简短中文说明筛选或淘汰的主要依据。"
    )

    @model_validator(mode="after")
    def validate_decision(self) -> SubmitContentFilterRequest:
        """@brief 核验筛选结论无重复标识，且条目数量与所选模式严格一致。

        @return 校验通过的请求实例
        """
        validate_content_filter_selection(self.mode, self.selected_ids)
        return self


#: 按需内容过滤子会话的工具名称到严格请求模型映射表。
CONTENT_FILTER_MODELS: dict[str, type[ToolRequestModel]] = {
    CONTENT_FILTER_TOOL: SubmitContentFilterRequest,
}
