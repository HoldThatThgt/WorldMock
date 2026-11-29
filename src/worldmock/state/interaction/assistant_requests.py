"""@brief 个人助手子会话六个内部工具的严格请求模型与单源校验复用。"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from worldmock.state.interaction.requests import (
    MEMORY_TIME_PATTERN,
    contains_hex_identity,
    validate_memory_keyword,
)
from worldmock.state.interaction.schema import ToolRequestModel
from worldmock.state.interaction.search_requests import (
    InspectGoodsOffersRequest,
    SearchGoodsRequest,
    SearchPlacesRequest,
    validate_distinct_ids,
    validate_page_limit,
    validate_page_offset,
)
from worldmock.state.logging import _LOGGER

#: 数字足迹查询关键词去掉首尾空白后的字符上限。
FOOTPRINT_KEYWORD_MAX_CHARS = 100
#: 个人助手解答正文去掉首尾空白后的字符上限。
ASSISTANT_REPLY_MAX_CHARS = 2000
#: 个人助手单轮解答引用商品或地点标识的数量上限。
ASSISTANT_REFERENCED_IDS_MAX = 10

__all__ = [
    "ASSISTANT_REFERENCED_IDS_MAX",
    "ASSISTANT_REPLY_MAX_CHARS",
    "ASSISTANT_SESSION_MODELS",
    "FOOTPRINT_KEYWORD_MAX_CHARS",
    "InspectGoodsOffersRequest",
    "QueryFootprintsRequest",
    "QueryMemoriesRequest",
    "SearchGoodsRequest",
    "SearchPlacesRequest",
    "SubmitAssistantReplyRequest",
    "validate_assistant_reply",
]


def _validate_iso_date(value: str | None, field_name: str) -> str | None:
    """@brief 核验可选日期过滤参数为真实存在的规范 ISO 日历日期。"""
    if value is None:
        return None
    try:
        date.fromisoformat(value)
    except ValueError as error:
        _LOGGER.error("QueryFootprintsRequest %s is not a valid calendar date: %r", field_name, value)
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD calendar date") from error
    return value


def _validate_footprint_keyword(value: str | None) -> str | None:
    """@brief 核验数字足迹筛选关键词去掉首尾空白后不超过 100 字。"""
    if value is None:
        return None
    stripped = value.strip()
    if len(stripped) > FOOTPRINT_KEYWORD_MAX_CHARS:
        _LOGGER.error(
            "QueryFootprintsRequest keyword exceeds %d characters", FOOTPRINT_KEYWORD_MAX_CHARS,
        )
        raise ValueError(f"keyword must be within {FOOTPRINT_KEYWORD_MAX_CHARS} characters")
    return stripped


def validate_assistant_reply(value: str) -> str:
    """@brief 校验个人助手解答正文非空白、去首尾空白不超过 2000 字且不含八位以上十六进制内部标识。"""
    stripped = value.strip()
    if not stripped:
        _LOGGER.error("Assistant reply is blank")
        raise ValueError("reply must not be blank")
    if len(stripped) > ASSISTANT_REPLY_MAX_CHARS:
        _LOGGER.error("Assistant reply exceeds %d characters", ASSISTANT_REPLY_MAX_CHARS)
        raise ValueError(f"reply must be within {ASSISTANT_REPLY_MAX_CHARS} characters")
    if contains_hex_identity(value):
        _LOGGER.error("Assistant reply contains a hexadecimal internal identifier")
        raise ValueError("reply must not contain hexadecimal internal identifiers")
    return stripped


class QueryMemoriesRequest(ToolRequestModel):
    """@brief 按类别、时间范围与可选关键词只读检索数字人本人已发布记忆及看法。"""

    #: 记忆类别筛选，不限类别时写全部。
    category: Literal["饮食", "工作", "生活", "全部"] = Field(description="按记忆类别筛选，不限类别写全部。")
    #: 时间范围表达式（今天、日期、区间、月份、年份或全部）。
    time: str = Field(pattern=MEMORY_TIME_PATTERN, description="要检索的时间范围，如今天、日期、月份或全部。")
    #: 可选检索关键词，不按关键词筛选写 null。
    keyword: str | None = Field(description="按关键词筛选记忆正文，不设关键词写 null。")
    #: 是否同时返回已沉淀的人际关系看法与事物偏好。
    include_views: bool = Field(description="是否同时返回人物已沉淀的人际关系与事物偏好看法。")

    @field_validator("keyword")
    @classmethod
    def validate_keyword(cls, value: str | None) -> str | None:
        """@brief 单行委托共用记忆关键词校验函数。"""
        return validate_memory_keyword(value)


class QueryFootprintsRequest(ToolRequestModel):
    """@brief 按领域、日期区间与关键词只读统计并分页查询数字人客观数字足迹。"""

    #: 要查询的数字足迹领域。
    domain: Literal["purchases", "stays", "app_usage", "activities"] = Field(
        description="要查询的数字足迹领域：消费账单、地点停留、应用使用时长或活动记录。"
    )
    #: 起始本地日期（YYYY-MM-DD），不设下界写 null。
    start_date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] | None = Field(
        description="起始本地日期（YYYY-MM-DD），不设下界写 null。"
    )
    #: 截止本地日期（YYYY-MM-DD），不设上界写 null。
    end_date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")] | None = Field(
        description="截止本地日期（YYYY-MM-DD），不设上界写 null。"
    )
    #: 可选名称筛选关键词，不设关键词写 null。
    keyword: Annotated[str, Field(pattern=r"\S")] | None = Field(
        description="按商品、店铺、地点、应用或活动名称筛选的关键词，不限写 null。"
    )
    #: 本页返回明细条数。
    limit: int = Field(description="本页返回明细条数。")
    #: 分页起始偏移量。
    offset: int = Field(description="分页起始偏移量。")

    @field_validator("start_date")
    @classmethod
    def validate_start_date(cls, value: str | None) -> str | None:
        """@brief 核验起始日期为真实日历日期。"""
        return _validate_iso_date(value, "start_date")

    @field_validator("end_date")
    @classmethod
    def validate_end_date(cls, value: str | None) -> str | None:
        """@brief 核验截止日期为真实日历日期。"""
        return _validate_iso_date(value, "end_date")

    @field_validator("keyword")
    @classmethod
    def validate_keyword(cls, value: str | None) -> str | None:
        """@brief 核验关键词去空白后的长度上限。"""
        return _validate_footprint_keyword(value)

    @field_validator("limit")
    @classmethod
    def validate_limit(cls, value: int) -> int:
        """@brief 单行委托共用分页条数校验。"""
        return validate_page_limit(value)

    @field_validator("offset")
    @classmethod
    def validate_offset(cls, value: int) -> int:
        """@brief 单行委托共用分页偏移校验。"""
        return validate_page_offset(value)

    @model_validator(mode="after")
    def validate_date_range(self) -> QueryFootprintsRequest:
        """@brief 起止日期同时非空时要求起始日期不晚于截止日期。"""
        if self.start_date is not None and self.end_date is not None and self.start_date > self.end_date:
            _LOGGER.error(
                "QueryFootprintsRequest start_date %s is after end_date %s",
                self.start_date,
                self.end_date,
            )
            raise ValueError("start_date must not be after end_date")
        return self


class SubmitAssistantReplyRequest(ToolRequestModel):
    """@brief 提交个人助手自然语言参谋解答与经白名单核验的推荐商品及地点编号。"""

    #: 面向数字人的自然语言解答正文。
    reply: str = Field(pattern=r"\S", description="面向数字人的完整自然语言参谋解答正文。")
    #: 解答中推荐并附带实时报价卡片的商品编号列表。
    referenced_goods_ids: list[Annotated[str, Field(pattern=r"\S")]] = Field(
        description="解答中推荐并需附带实时报价卡片的商品编号列表，无推荐写空列表。"
    )
    #: 解答中推荐并附带实时出行卡片的地点编号列表。
    referenced_place_ids: list[Annotated[str, Field(pattern=r"\S")]] = Field(
        description="解答中推荐并需附带实时出行卡片的地点编号列表，无推荐写空列表。"
    )

    @field_validator("reply")
    @classmethod
    def validate_reply(cls, value: str) -> str:
        """@brief 单行委托个人助手解答正文校验。"""
        return validate_assistant_reply(value)

    @field_validator("referenced_goods_ids")
    @classmethod
    def validate_goods_ids(cls, value: list[str]) -> list[str]:
        """@brief 单行委托校验至多 10 个互不重复的商品编号。"""
        return validate_distinct_ids(value, 0, ASSISTANT_REFERENCED_IDS_MAX, "referenced_goods_ids")

    @field_validator("referenced_place_ids")
    @classmethod
    def validate_place_ids(cls, value: list[str]) -> list[str]:
        """@brief 单行委托校验至多 10 个互不重复的地点编号。"""
        return validate_distinct_ids(value, 0, ASSISTANT_REFERENCED_IDS_MAX, "referenced_place_ids")


#: 个人助手子会话六个内部工具的固定顺序参数模型表。
ASSISTANT_SESSION_MODELS: dict[str, type[ToolRequestModel]] = {
    "query_memories": QueryMemoriesRequest,
    "query_footprints": QueryFootprintsRequest,
    "search_goods": SearchGoodsRequest,
    "inspect_goods_offers": InspectGoodsOffersRequest,
    "search_places": SearchPlacesRequest,
    "submit_assistant_reply": SubmitAssistantReplyRequest,
}
