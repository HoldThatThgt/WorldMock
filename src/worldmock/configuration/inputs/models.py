"""@brief 多数字人设与双维模型路由配置的严格 TOML 输入模型。"""

from __future__ import annotations

import logging
import math
from datetime import date, datetime
from typing import Annotated, Literal, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, ConfigDict, Field, field_validator, model_validator

from worldmock.exchange_engine.definitions.types import ReliefLevel
from worldmock.foundation.models import DeepFrozenModel

_LOGGER = logging.getLogger(__name__)

#: 输入明确拒绝的已删除人设模板字段。
LEGACY_TEMPLATE_FIELDS = frozenset({
    "occupation", "routine_preference", "consumption_preference", "risk_preference",
})


_Item = TypeVar("_Item")
#: 数组：TOML 数组读入后冻结成元组；容器这一层不按严格模式（TOML 解析出来的是 list），元素仍按严格模式校验。
Array = Annotated[tuple[_Item, ...], Field(strict=False)]


class InputModel(DeepFrozenModel):
    """@brief 输入保留真实 TOML 类型并拒绝未知字段。"""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


def _invalid(reason: str) -> None:
    """@brief 输入异常以英文记录后交给所属文件的登记错误处理。"""
    _LOGGER.error("Environment input is invalid: %s", reason)
    raise ValueError(reason)


class BodyInitialConfig(InputModel):
    """@brief 人物声明的身体质量、能量与睡眠债初值。"""

    mass_kg: float = Field(gt=0, le=300, allow_inf_nan=False)
    initial_energy_kcal: float = Field(ge=0, le=2400, allow_inf_nan=False)
    initial_sleep_debt_hours: float = Field(ge=0, allow_inf_nan=False)


class WorkShift(InputModel):
    """@brief 当日半开班次与按分钟声明的休息时段。"""

    starts: int = Field(ge=0, lt=1440)
    ends: int = Field(gt=0, le=1440)
    breaks: Array[Array[int]]

    @model_validator(mode="after")
    def validate_shift(self) -> WorkShift:
        """@brief 班次和休息区间有正长度、升序且互不重叠。"""
        if self.starts >= self.ends:
            _invalid("work shift must satisfy 0 <= starts < ends <= 1440")
        if any(len(pair) != 2 or not self.starts <= pair[0] < pair[1] <= self.ends for pair in self.breaks):
            _invalid("work shift breaks must lie within the shift")
        if any(left[1] > right[0] for left, right in zip(self.breaks, self.breaks[1:])):
            _invalid("work shift breaks must be ascending and must not overlap")
        return self


class WorkSchedule(InputModel):
    """@brief 按地点显示名声明的工作安排，未声明的星期不当班。"""

    workplace: str = Field(min_length=1, pattern=r"\S")
    weekly: dict[str, WorkShift]
    exceptions: dict[str, WorkShift | Array[WorkShift]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_schedule(self) -> WorkSchedule:
        """@brief 星期使用既有零至六，日期覆盖与休息日期不得冲突。"""
        if set(self.weekly) - set("0123456"):
            _invalid("work_schedule weekly contains an invalid weekday")
        for value in self.exceptions:
            if not _canonical_date(value):
                _invalid("work_schedule exception dates must use canonical ISO format")
        if any(isinstance(shift, (list, tuple)) and shift for shift in self.exceptions.values()):
            _invalid("work_schedule exceptions must contain a shift or an empty list")
        return self


def _canonical_date(value: str) -> bool:
    """@brief 判断日期是否为规范的 ISO 日历日期。"""
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        _LOGGER.error("Calendar date is invalid: %s", value)
        return False


def _hour_window(window: tuple[float, ...]) -> tuple[float, ...]:
    """@brief 时段只检查一条：恰好两个有限的小时数，起点小于终点；不检查范围、跨度或与其他时段的关系。"""
    if len(window) != 2 or any(not math.isfinite(value) for value in window) or not window[0] < window[1]:
        _invalid("must be two finite hours with start < end")
    return window


#: 时段：自午夜起的小时数 [起点, 终点]，越过午夜的时刻写成大于 24 的小时数。
HourWindow = Annotated[tuple[float, ...], Field(strict=False), AfterValidator(_hour_window)]
#: 口味数组与联系渠道数组里的一项：非空白文字，用词由数据集决定。
NonBlankText = Annotated[str, Field(pattern=r"\S")]


class Identity(InputModel):
    """@brief 人物卡片的身份：年龄、职业、居住方式。年龄不进任何计算，只要求是严格整数，不设范围。"""

    age: int
    occupation: str = Field(min_length=1, max_length=20)
    living_arrangement: str = Field(min_length=1, max_length=30)


class Situation(InputModel):
    """@brief 人物卡片的当下处境：本周在忙什么、在意什么。"""

    busy_this_week: str = Field(min_length=1, max_length=60)
    cares_about: str = Field(min_length=1, max_length=60)


class Relationship(InputModel):
    """@brief 人物卡片的一条关系：姓名或称谓、角色、亲密度（0 到 30）与一到三个联系渠道。

    渠道的用词不设闭集，每项只要求非空白；卡片文本把关系写成「渠道、渠道联系」，所以至少一项，至多三项是提示容量的条数上限。
    """

    name_or_appellation: str = Field(min_length=1, max_length=12)
    role: str = Field(min_length=1, max_length=12)
    intimacy: int = Field(ge=0, le=30)
    channels: Array[NonBlankText] = Field(min_length=1, max_length=3)


class HabitDeclaration(InputModel):
    """@brief 人设表里的一条习惯签名：情境、反应与写成两个小时数的时段。"""

    trigger: str = Field(min_length=1, max_length=30)
    response: str = Field(min_length=1, max_length=40)
    time_window: HourWindow


class Tastes(InputModel):
    """@brief 人物卡片的口味：内容题材、饮食喜好、常用媒介三个数组（都可以为空），以及重样厌倦度与熟店依恋度
    两个四档档位（必填，没有缺省值）。"""

    content_genres: Array[NonBlankText] = Field(max_length=6)
    food_preferences: Array[NonBlankText] = Field(max_length=6)
    media: Array[NonBlankText] = Field(max_length=4)
    #: 重样厌倦度：同一样东西吃多了多快觉得腻；每档的数值见 docs/design/02-exchange-engine.md「吃腻与吃顺口」。
    repeat_fatigue: ReliefLevel
    #: 熟店依恋度：同一样东西多快吃成常吃顺口的；每档的数值见同一节。
    familiar_attachment: ReliefLevel


class PersonaConfig(InputModel):
    """@brief 单个人物的声明表：位置与初始资源、工作安排，以及由数据集直接填写的完整人物卡片。

    卡片字段没有缺省值；下班、到家两个时段不写表示没有固定时刻。时段之间不做任何先后或重叠检查。
    """

    schema_version: Literal[4]
    agent_id: int = Field(gt=0)
    name: str = Field(min_length=1, pattern=r"\S")
    background_story: str = Field(min_length=1)
    health_habits: str | None = None
    social_style: str | None = None
    home_location: str = Field(min_length=1, pattern=r"\S")
    initial_location: str = Field(min_length=1, pattern=r"\S")
    initial_balance_fen: int = Field(ge=0)
    initial_relaxation_need: float = Field(ge=0, le=1, allow_inf_nan=False)
    initial_social_need: float = Field(ge=0, le=1, allow_inf_nan=False)
    social_need_growth_per_hour: float = Field(ge=0.02, le=0.10, allow_inf_nan=False)
    body: BodyInitialConfig
    work_schedule: WorkSchedule | None = None
    chronotype_midsleep: float = Field(ge=0, lt=24, allow_inf_nan=False)
    sleep_need_hours: float = Field(ge=7, le=9, allow_inf_nan=False)
    wake_window: HourWindow
    leave_home_window: HourWindow
    lunch_window: HourWindow
    dinner_window: HourWindow
    bedtime_window: HourWindow
    leave_work_window: HourWindow | None = None
    arrive_home_window: HourWindow | None = None
    identity: Identity
    situation: Situation
    relationships: Array[Relationship] = Field(max_length=4)
    habits: Array[HabitDeclaration] = Field(max_length=5)
    tastes: Tastes
    coping: str = Field(min_length=1, max_length=60)


class CalendarConfig(InputModel):
    """@brief 运行日历沿用特殊日期和排班核对事实。"""

    spring_festival_dates: Array[str]
    makeup_work_dates: Array[str]
    overtime_opportunity_dates: Array[str]
    sick_leave_date: str
    personal_leave_date: str
    social_dinner_date: str

    @model_validator(mode="after")
    def validate_dates(self) -> CalendarConfig:
        """@brief 日期规范且同一日期列表无重复。"""
        groups = (self.spring_festival_dates, self.makeup_work_dates, self.overtime_opportunity_dates)
        for values in groups:
            if len(set(values)) != len(values) or any(not _canonical_date(value) for value in values):
                _invalid("calendar date lists must contain unique canonical ISO dates")
        for value in (self.sick_leave_date, self.personal_leave_date, self.social_dinner_date):
            if not _canonical_date(value):
                _invalid("calendar dates must use canonical ISO format")
        return self


#: 常驻必填认知阶段闭集：主决策、搜索子会话、零点计划、日/月/年回顾。
MODEL_STAGES = ("action", "search", "plan_day", "digest")
#: 人物级模型覆盖可指定的全部认知阶段闭集（含可选个人助手子会话）。
OVERRIDE_MODEL_STAGES = ("action", "search", "assistant", "plan_day", "digest")


class ModelProfileConfig(InputModel):
    """@brief 单个命名模型档的非密端点、凭据引用、容量与校验预算。"""

    provider: Literal["openai_compatible"]
    base_url: str = Field(min_length=1)
    requested_model: str = Field(min_length=1, pattern=r"\S")
    api_key_env: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    metadata_url: str = Field(min_length=1)
    context_window: int = Field(ge=262144)
    thinking: bool
    max_output_tokens: int = Field(gt=0)
    compact_trigger_tokens: int = Field(default=80000, ge=16384)
    prompt_cache_key: bool = False
    max_retries: int = Field(default=0, ge=0, le=10)
    transport_max_retries: int = Field(default=3, ge=0, le=10)
    max_react_turns: int = Field(default=16, ge=1, le=64)
    reflection_validation_max_retries: int = Field(default=3, ge=0, le=5)
    day_plan_validation_max_retries: int = Field(default=3, ge=0, le=5)

    @model_validator(mode="after")
    def validate_compact_trigger(self) -> ModelProfileConfig:
        """@brief 核对日内压缩阈值严格小于上下文窗口的 85%。"""
        if self.compact_trigger_tokens >= int(self.context_window * 0.85):
            _invalid("compact_trigger_tokens must be strictly less than int(context_window * 0.85)")
        return self


class ModelStageOverride(InputModel):
    """@brief 单个人物在五个认知阶段中可覆盖的模型档名称；至少指定一个阶段。"""

    #: 主决策循环覆盖模型档名称。
    action: NonBlankText | None = None
    #: 搜索子会话覆盖模型档名称。
    search: NonBlankText | None = None
    #: 个人助手子会话覆盖模型档名称。
    assistant: NonBlankText | None = None
    #: 零点当日计划覆盖模型档名称。
    plan_day: NonBlankText | None = None
    #: 日/月/年记忆回顾覆盖模型档名称。
    digest: NonBlankText | None = None

    @model_validator(mode="after")
    def validate_non_empty_override(self) -> ModelStageOverride:
        """@brief 人物覆盖项至少提供一个非空阶段模型档。"""
        if all(getattr(self, stage) is None for stage in OVERRIDE_MODEL_STAGES):
            _invalid("agent_overrides entry must set at least one stage")
        return self


class ModelRoutingConfig(InputModel):
    """@brief 认知阶段、个人助手应用与人物编号三维模型路由表。"""

    #: 主决策循环默认模型档名称。
    action: str = Field(min_length=1, pattern=r"\S")
    #: 搜索子会话默认模型档名称。
    search: str = Field(min_length=1, pattern=r"\S")
    #: 个人助手子会话阶段默认模型档名称；无个人助手环境时省略。
    assistant: NonBlankText | None = None
    #: 按个人助手应用 app_id 指定的专属模型档映射。
    assistant_apps: dict[NonBlankText, NonBlankText] = Field(default_factory=dict)
    #: 零点当日计划默认模型档名称。
    plan_day: str = Field(min_length=1, pattern=r"\S")
    #: 日/月/年记忆回顾默认模型档名称。
    digest: str = Field(min_length=1, pattern=r"\S")
    #: 按规范正整数人物编号字符串索引的人物阶段覆盖表。
    agent_overrides: dict[str, ModelStageOverride] = Field(default_factory=dict)

    @field_validator("agent_overrides")
    @classmethod
    def validate_agent_keys(cls, value: dict[str, ModelStageOverride]) -> dict[str, ModelStageOverride]:
        """@brief 人物覆盖键必须是规范正整数字符串（如 '2'）。"""
        for key in value:
            if not (key.isascii() and key.isdigit() and int(key) > 0 and str(int(key)) == key):
                _invalid(f"agent_overrides key {key!r} must be a canonical positive integer string")
        return value


def has_assistant_routing(routing: ModelRoutingConfig) -> bool:
    """@brief 判断模型路由表是否声明了任何个人助手路由项（阶段默认、应用专属或人物覆盖）。"""
    return (
        routing.assistant is not None
        or bool(routing.assistant_apps)
        or any(override.assistant is not None for override in routing.agent_overrides.values())
    )


def resolve_assistant_profile_id(routing: ModelRoutingConfig, app_id: str, agent_id: int) -> str | None:
    """@brief 按「人物级覆盖 -> 应用级路由 -> 阶段默认」三级优先级解析个人助手模型档名称。"""
    override = routing.agent_overrides.get(str(agent_id))
    if override is not None and override.assistant is not None:
        return override.assistant
    app_profile = routing.assistant_apps.get(app_id)
    if app_profile is not None:
        return app_profile
    return routing.assistant


def referenced_profile_ids(routing: ModelRoutingConfig) -> tuple[str, ...]:
    """@brief 按稳定顺序去重返回默认路由、个人助手应用路由与人物覆盖实际引用的全部模型档名称。"""
    names: list[str] = [getattr(routing, stage) for stage in MODEL_STAGES]
    if routing.assistant is not None:
        names.append(routing.assistant)
    for app_id in sorted(routing.assistant_apps):
        names.append(routing.assistant_apps[app_id])
    for key in sorted(routing.agent_overrides, key=int):
        override = routing.agent_overrides[key]
        for stage in OVERRIDE_MODEL_STAGES:
            value = getattr(override, stage)
            if value is not None:
                names.append(value)
    return tuple(dict.fromkeys(names))


class RunConfig(InputModel):
    """@brief 一次多数字人运行的时区、时间、唯一种子、节律与多维模型配置；结构版本为 5。"""

    #: 运行配置文件结构版本号。
    schema_version: Literal[5]
    #: 全局确定性随机种子整数。
    seed: int
    #: 运行场景本地 IANA 时区名称。
    timezone: str = Field(min_length=1)
    #: 实验开始时刻（整点带偏移日期时间）。
    start_time: datetime
    #: 实验结束时刻（整点带偏移日期时间）。
    stop_time: datetime
    #: 长时活动周期性反馈间隔秒数。
    activity_feedback_seconds: int = Field(ge=60, le=86400)
    #: 无外部事件时的复议唤醒间隔秒数。
    reconsideration_interval_seconds: int = Field(default=5400, gt=0, le=86400)
    #: 进行中活动播报进展的到期秒数。
    progress_report_interval_seconds: int = Field(default=1800, gt=0)
    #: 运行特殊日期与排班日历。
    calendar: CalendarConfig
    #: 命名模型档配置表。
    models: dict[str, ModelProfileConfig]
    #: 三维认知阶段、个人助手应用与人物模型路由表。
    model_routing: ModelRoutingConfig

    @model_validator(mode="after")
    def validate_times(self) -> RunConfig:
        """@brief 带偏移原生日期时间按自身偏移整点，偏移与运行时区一致。"""
        for name in ("start_time", "stop_time"):
            value = getattr(self, name)
            if value.utcoffset() is None:
                _invalid(f"{name} must be timezone-aware")
            if value.minute or value.second or value.microsecond:
                _invalid("start_time and stop_time must fall on whole hours")
        try:
            zone = ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError:
            _invalid("run time interval or timezone is invalid")
        if self.stop_time <= self.start_time or any(
            value.utcoffset() != value.astimezone(zone).utcoffset() for value in (self.start_time, self.stop_time)
        ):
            _invalid("run time interval or timezone is invalid")
        return self

    @model_validator(mode="after")
    def validate_models_and_routing(self) -> RunConfig:
        """@brief 核对模型档字典非空、键非空白，且全部路由与覆盖引用的档位均存在。"""
        if not self.models:
            _invalid("models must declare at least one profile")
        for key in self.models:
            if not key.strip():
                _invalid("model profile name must not be blank")
        for profile_id in referenced_profile_ids(self.model_routing):
            if profile_id not in self.models:
                _invalid(f"model_routing references unknown profile {profile_id!r}")
        return self


class ModelMetadata(InputModel):
    """@brief 已从实际模型服务核验的上下文容量和可选输出上限。"""

    #: 请求的模型标识。
    requested_model: str
    #: 模型容量元数据核验端点 URL。
    metadata_url: str
    #: 从模型服务端核验的总上下文容量令牌数。
    context_window: int = Field(gt=0)
    #: 模型服务端可选给出的最大输出令牌上限；缺失时为空。
    max_output_tokens: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def validate_output(self) -> ModelMetadata:
        """@brief 输出上限非空时不得超过输入加输出的总容量。"""
        if self.max_output_tokens is not None and self.max_output_tokens > self.context_window:
            _invalid("model output limit exceeds the context window")
        return self


def effective_max_tokens(configured: int, metadata: ModelMetadata) -> int:
    """@brief 计算有效输出上限：服务端给出输出上限时取配置与服务端较小值，未给出时取配置值。"""
    if metadata.max_output_tokens is None:
        return configured
    return min(configured, metadata.max_output_tokens)
