"""@brief 多数字人三维静态本体、起点快照与多维模型路由配置的严格 TOML 输入模型。"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime
from typing import Annotated, Literal, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AfterValidator, ConfigDict, Field, field_validator, model_validator

from worldmock.exchange_engine.definitions.types import ReliefLevel
from worldmock.foundation.models import DeepFrozenModel
from worldmock.foundation.time.calendar import ISO_WEEKDAYS, clock_minutes

_LOGGER = logging.getLogger(__name__)

_Item = TypeVar("_Item")
#: 数组：TOML 数组读入后冻结成元组；容器这一层不按严格模式（TOML 解析出来的是 list），元素仍按严格模式校验。
Array = Annotated[tuple[_Item, ...], Field(strict=False)]
#: 非空白文字字段：至少含一个非空白字符，用词由数据集决定。
NonBlankText = Annotated[str, Field(pattern=r"\S")]
#: 人物饮食、内容与常用应用各偏好列表的条数上限。
PREFERENCES_MAX_ITEMS: int = 32
#: 模拟起点既往事实列表的条数上限。
PRIOR_FACTS_MAX_ITEMS: int = 32
#: 模拟起点既往事实各条字符总和（Python len）上限。
PRIOR_FACTS_MAX_CHARS: int = 2400

#: 生理体质字段禁止声明显式钟点或睡眠钟点锚句的正则表。
_CONSTITUTION_CLOCK_PATTERNS = (
    re.compile(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b", re.ASCII),
    re.compile(r"(?<!\d)(?:[01]?\d|2[0-4])\s*点(?:半|[0-5]?\d分?)?"),
    re.compile(r"(?:起床|入睡|就寝|睡觉|熬夜)[^\n，。；]{0,10}\d"),
)


class InputModel(DeepFrozenModel):
    """@brief 输入保留真实 TOML 类型并拒绝未知字段。"""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


def _invalid(reason: str) -> None:
    """@brief 输入异常以英文记录后交给所属文件的登记错误处理。"""
    _LOGGER.error("Environment input is invalid: %s", reason)
    raise ValueError(reason)


def _canonical_date(value: str) -> bool:
    """@brief 判断日期是否为规范的 ISO 日历日期。"""
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        _LOGGER.error("Calendar date is invalid: %s", value)
        return False


def _clock_window(window: tuple[str, ...]) -> tuple[str, ...]:
    """@brief 校验 HH:MM 钟点窗：恰好两项合法钟点且起点早于终点（终点允许 24:00）。"""
    if len(window) != 2:
        _invalid("must be two HH:MM clock times with start < end")
    try:
        start = clock_minutes(window[0])
        end = clock_minutes(window[1], allow_day_end=True)
    except ValueError:
        _invalid("must be two HH:MM clock times with start < end")
    if start >= end:
        _invalid("must be two HH:MM clock times with start < end")
    return window


#: 钟点时段：两个 "HH:MM" 钟点字符串构成的半开区间 [起点, 终点]，终点允许 "24:00"。
ClockWindow = Annotated[tuple[str, ...], Field(strict=False), AfterValidator(_clock_window)]


def _shift_bounds(shift: WorkShift) -> tuple[int, int]:
    """@brief 解析班次起止钟点分钟数并校验 0 <= start < end <= 1440。"""
    try:
        start, end = shift.start_minutes, shift.end_minutes
    except ValueError:
        _invalid("work shift must satisfy 0 <= starts < ends <= 1440")
    if start >= end:
        _invalid("work shift must satisfy 0 <= starts < ends <= 1440")
    return start, end


class PhysiologyConfig(InputModel):
    """@brief 人物跨时间不变的生理本体：年龄、体格、昼夜与进食节律及体质说明。"""

    #: 生理年龄，仅进静态角色，不参与数值计算。
    age: int
    #: 体重（公斤），驱动基础代谢与活动消耗。
    mass_kg: float = Field(gt=0, le=300, allow_inf_nan=False)
    #: 自由日睡眠中点（小时），驱动昼夜困意相位。
    chronotype_midsleep: float = Field(ge=0, lt=24, allow_inf_nan=False)
    #: 每日基础睡眠需要（小时），驱动欠觉公式。
    sleep_need_hours: float = Field(ge=7, le=9, allow_inf_nan=False)
    #: 午餐进食钟点窗（"HH:MM"），驱动饥饿加成。
    lunch_window: ClockWindow
    #: 晚餐进食钟点窗（"HH:MM"），驱动饥饿加成。
    dinner_window: ClockWindow
    #: 可选躯体过敏、慢性特征与日常体力活动倾向；严禁声明显式钟点或睡眠锚句。
    constitution: NonBlankText | None = None

    @field_validator("constitution")
    @classmethod
    def validate_constitution(cls, value: str | None) -> str | None:
        """@brief 禁止在生理体质说明中声明显式钟点或睡眠钟点锚句。

        @param value 生理体质说明文本或空值
        @return 通过校验的原值
        """
        if value is not None and any(pattern.search(value) for pattern in _CONSTITUTION_CLOCK_PATTERNS):
            _invalid(
                "constitution must not declare clock times or sleep-clock anchors; "
                "use physiology sleep parameters instead"
            )
        return value


class PsychologyDrivesConfig(InputModel):
    """@brief 心理动力学、享乐适应与消费冲动超参：社交增长率、重样厌倦度、熟店依恋度与冲动敏感度。"""

    #: 清醒时社交需要每小时自然增长量。
    social_need_growth_per_hour: float = Field(ge=0.02, le=0.10, allow_inf_nan=False)
    #: 重样厌倦度四档枚举，驱动口味表半衰期与角色定性句。
    repeat_fatigue: ReliefLevel
    #: 熟店依恋度四档枚举，驱动口味表半衰期与角色定性句。
    familiar_attachment: ReliefLevel
    #: 消费冲动敏感度四档枚举，驱动执念表脉冲增益、预算阻力与角色定性句。
    impulse_sensitivity: ReliefLevel


class OceanTraitsConfig(InputModel):
    """@brief 大五人格（OCEAN）五因子定性描述，整体进入统一静态角色。"""

    #: 开放性定性描述。
    openness: NonBlankText
    #: 尽责性定性描述。
    conscientiousness: NonBlankText
    #: 外倾性定性描述。
    extraversion: NonBlankText
    #: 宜人性定性描述。
    agreeableness: NonBlankText
    #: 神经质定性描述。
    neuroticism: NonBlankText


class AdaptationsConfig(InputModel):
    """@brief 心理特征适应层：消费与生活价值观、压力应对方式。"""

    #: 消费与生活价值观定性描述。
    values: NonBlankText
    #: 压力应对方式定性描述。
    coping: NonBlankText


class PreferencesConfig(InputModel):
    """@brief 心理领域品味层：饮食喜好、内容题材与常用应用列表。"""

    #: 饮食喜好列表（允许为空，至多三十二项）。
    food: Array[NonBlankText] = Field(max_length=PREFERENCES_MAX_ITEMS)
    #: 内容题材列表（允许为空，至多三十二项）。
    content: Array[NonBlankText] = Field(max_length=PREFERENCES_MAX_ITEMS)
    #: 常用应用列表（允许为空，至多三十二项）。
    apps: Array[NonBlankText] = Field(max_length=PREFERENCES_MAX_ITEMS)


class PsychologyConfig(InputModel):
    """@brief 人物跨时间不变的心理本体：动力学超参、大五特质、特征适应与领域品味。"""

    #: 心理动力学与享乐适应超参。
    drives: PsychologyDrivesConfig
    #: 大五人格五因子定性描述。
    traits: OceanTraitsConfig
    #: 价值观与压力应对特征适应。
    adaptations: AdaptationsConfig
    #: 饮食、内容与常用应用领域品味。
    preferences: PreferencesConfig


class WorkShift(InputModel):
    """@brief 当日半开班次与按 "HH:MM" 声明的休息时段。"""

    #: 班次开始钟点（"HH:MM"）。
    starts: str
    #: 班次结束钟点（"HH:MM"，允许 "24:00"）。
    ends: str
    #: 班次内升序且不重叠的休息钟点窗元组。
    breaks: Array[ClockWindow] = ()

    @property
    def start_minutes(self) -> int:
        """@brief 返回班次开始时刻距当地零点的分钟数。"""
        return clock_minutes(self.starts)

    @property
    def end_minutes(self) -> int:
        """@brief 返回班次结束时刻距当地零点的分钟数（24:00 为 1440）。"""
        return clock_minutes(self.ends, allow_day_end=True)

    @property
    def break_ranges(self) -> tuple[tuple[int, int], ...]:
        """@brief 返回班次内各休息时段的分钟起止二元组。"""
        return tuple((clock_minutes(pair[0]), clock_minutes(pair[1], allow_day_end=True)) for pair in self.breaks)

    @model_validator(mode="after")
    def validate_shift(self) -> WorkShift:
        """@brief 班次和休息区间有正长度、升序且互不重叠。"""
        start, end = _shift_bounds(self)
        ranges = self.break_ranges
        if any(not start <= pair[0] < pair[1] <= end for pair in ranges):
            _invalid("work shift breaks must lie within the shift")
        if any(left[1] > right[0] for left, right in zip(ranges, ranges[1:])):
            _invalid("work shift breaks must be ascending and must not overlap")
        return self


class WorkSchedule(InputModel):
    """@brief 按地点显示名声明的工作安排，未声明的星期不当班。"""

    #: 工作地点完整显示名。
    workplace: NonBlankText
    #: 每周按英文星期缩写（mon..sun）索引的班次映射。
    weekly: dict[str, WorkShift]
    #: 按规范 ISO 日期整日覆盖的特殊班次或空数组映射。
    exceptions: dict[str, WorkShift | Array[WorkShift]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_schedule(self) -> WorkSchedule:
        """@brief 星期使用 mon..sun 英文简写，日期覆盖与休息日期合法。"""
        if set(self.weekly) - set(ISO_WEEKDAYS):
            _invalid("work_schedule weekly contains an invalid weekday")
        for value in self.exceptions:
            if not _canonical_date(value):
                _invalid("work_schedule exception dates must use canonical ISO format")
        if any(isinstance(shift, (list, tuple)) and shift for shift in self.exceptions.values()):
            _invalid("work_schedule exceptions must contain a shift or an empty list")
        return self


class Relationship(InputModel):
    """@brief 社会关系网络中的一条关系：称谓、社会角色、Granovetter 三档亲密度与联系渠道。"""

    #: 关系对象的姓名或称呼，作为人物已知关系白名单项。
    person: NonBlankText
    #: 关系对象的社会角色描述。
    role: NonBlankText
    #: Granovetter 三档语义亲密程度枚举。
    closeness: Literal["strong", "moderate", "weak"]
    #: 常用联系渠道非空白文本元组（一至三项）。
    channels: Array[NonBlankText] = Field(min_length=1, max_length=3)


class SociologyConfig(InputModel):
    """@brief 人物跨时间不变的社会本体：身份、居住、住处、出行、互动规范、班次与关系网。"""

    #: 职业或学业社会身份。
    occupation: NonBlankText
    #: 居住形态与家庭地域背景。
    living_arrangement: NonBlankText
    #: 人物自有住处地点完整显示名。
    home_location: NonBlankText
    #: 可选市内与城际出行方式习惯说明。
    mobility: NonBlankText | None = None
    #: 人际与社区互动规范说明。
    social_style: NonBlankText
    #: 可选制度考勤工作安排；省略表示无固定班次。
    work_schedule: WorkSchedule | None = None
    #: 社会关系网络元组（允许为空，至多八条，person 去空白唯一）。
    relationships: Array[Relationship] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def validate_relationships(self) -> SociologyConfig:
        """@brief 核对社会关系列表中的人物称谓去首尾空白后全局唯一。"""
        names = [item.person.strip() for item in self.relationships]
        if len(names) != len(set(names)):
            _invalid("sociology.relationships contains duplicate person names")
        return self


class InitialStateConfig(InputModel):
    """@brief 仅在实验起点生效一次的物理水位、资金水位、既往事实与阶段目标快照。"""

    #: 模拟起点所在地点完整显示名。
    location: NonBlankText
    #: 模拟起点账户余额（分）。
    balance_fen: int = Field(ge=0)
    #: 模拟起点身体能量（千卡，至多 2400）。
    energy_kcal: float = Field(ge=0, le=2400, allow_inf_nan=False)
    #: 模拟起点累计睡眠债（小时）。
    sleep_debt_hours: float = Field(ge=0, allow_inf_nan=False)
    #: 模拟起点放松需要水位（0 至 1）。
    relaxation_need: float = Field(ge=0, le=1, allow_inf_nan=False)
    #: 模拟起点社交需要水位（0 至 1）。
    social_need: float = Field(ge=0, le=1, allow_inf_nan=False)
    #: 开跑前已经发生的客观过去式事实元组（允许为空，至多三十二条，各条字符总长不超过 2400）。
    prior_facts: Array[NonBlankText] = Field(default=(), max_length=PRIOR_FACTS_MAX_ITEMS)
    #: 可选人物在起点已知的当下阶段个人目标（仅进零点计划）。
    current_goals: NonBlankText | None = None

    @field_validator("prior_facts")
    @classmethod
    def validate_prior_facts(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        """@brief 校验既往事实各条字符总和（Python len）不超过预算上限。

        @param value 已通过非空白与条数校验的既往事实元组
        @return 通过总字符预算校验的原元组
        """
        total_chars = sum(len(item) for item in value)
        if total_chars > PRIOR_FACTS_MAX_CHARS:
            _invalid(
                f"prior_facts total length exceeds {PRIOR_FACTS_MAX_CHARS} characters: "
                f"{total_chars} > {PRIOR_FACTS_MAX_CHARS}"
            )
        return value


class PersonaConfig(InputModel):
    """@brief 单个人物的声明表（schema_version = 7）：三维静态本体与模拟起点快照。"""

    #: 人设配置文件结构版本号。
    schema_version: Literal[7]
    #: 全局唯一正整数人物编号。
    agent_id: int = Field(gt=0)
    #: 去首尾空白后全局唯一的人物姓名。
    name: NonBlankText
    #: 跨时间不变的生理本体声明。
    physiology: PhysiologyConfig
    #: 跨时间不变的心理本体声明。
    psychology: PsychologyConfig
    #: 跨时间不变的社会本体声明。
    sociology: SociologyConfig
    #: 仅在实验起点生效一次的模拟起点快照。
    initial_state: InitialStateConfig


class CalendarConfig(InputModel):
    """@brief 运行日历沿用特殊日期和排班核对事实。"""

    #: 春节假期 ISO 日期元组。
    spring_festival_dates: Array[str]
    #: 调休补班 ISO 日期元组。
    makeup_work_dates: Array[str]
    #: 加班机会 ISO 日期元组。
    overtime_opportunity_dates: Array[str]
    #: 病假 ISO 日期。
    sick_leave_date: str
    #: 事假 ISO 日期。
    personal_leave_date: str
    #: 社交聚餐 ISO 日期。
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


#: 常驻必填认知阶段闭集：主决策、搜索子会话、零点计划、日/月/年回顾、按需内容过滤。
MODEL_STAGES: tuple[str, ...] = ("action", "search", "plan_day", "digest", "content_filter")
#: 人物级模型覆盖可指定的全部认知阶段闭集（含可选个人助手子会话）。
OVERRIDE_MODEL_STAGES: tuple[str, ...] = ("action", "search", "assistant", "plan_day", "digest", "content_filter")


class ModelProfileConfig(InputModel):
    """@brief 单个命名模型档的非密端点、凭据引用、容量与校验预算。"""

    #: 模型协议提供方类型。
    provider: Literal["openai_compatible"]
    #: 模型服务基础 URL。
    base_url: str = Field(min_length=1)
    #: 请求的模型标识。
    requested_model: str = Field(min_length=1, pattern=r"\S")
    #: 凭据环境变量名称。
    api_key_env: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    #: 模型容量元数据核验端点 URL。
    metadata_url: str = Field(min_length=1)
    #: 配置声明的上下文窗口令牌数。
    context_window: int = Field(ge=262144)
    #: 是否开启模型推理思考模式。
    thinking: bool
    #: 单次请求最大输出令牌数。
    max_output_tokens: int = Field(gt=0)
    #: 日会话触发上下文压缩的输入令牌阈值。
    compact_trigger_tokens: int = Field(default=80000, ge=16384)
    #: 是否发送显式前缀缓存键。
    prompt_cache_key: bool = False
    #: 协议层校验最大重试次数。
    max_retries: int = Field(default=0, ge=0, le=10)
    #: 网络传输层最大重试次数。
    transport_max_retries: int = Field(default=3, ge=0, le=10)
    #: 单次唤醒或子会话的最大工具交互回合数。
    max_react_turns: int = Field(default=16, ge=1, le=64)
    #: 记忆回顾校验最大重试次数。
    reflection_validation_max_retries: int = Field(default=3, ge=0, le=5)
    #: 零点当日计划校验最大重试次数。
    day_plan_validation_max_retries: int = Field(default=3, ge=0, le=5)
    #: 按需内容过滤协议校验与事实守卫最大重试次数。
    content_filter_validation_max_retries: int = Field(default=3, ge=0, le=5)

    @model_validator(mode="after")
    def validate_compact_trigger(self) -> ModelProfileConfig:
        """@brief 核对日内压缩阈值严格小于上下文窗口的 85%。"""
        if self.compact_trigger_tokens >= int(self.context_window * 0.85):
            _invalid("compact_trigger_tokens must be strictly less than int(context_window * 0.85)")
        return self


class ModelStageOverride(InputModel):
    """@brief 单个人物在六个认知阶段中可覆盖的模型档名称；至少指定一个阶段。"""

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
    #: 按需内容过滤覆盖模型档名称。
    content_filter: NonBlankText | None = None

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
    #: 按需内容过滤默认模型档名称。
    content_filter: NonBlankText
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
    """@brief 判断模型路由表是否声明了任何个人助手路由项（阶段默认、应用专属或人物覆盖）。

    @param routing 已校验的模型路由配置
    @return 存在任一个人助手路由项时返回真
    """
    return (
        routing.assistant is not None
        or bool(routing.assistant_apps)
        or any(override.assistant is not None for override in routing.agent_overrides.values())
    )


def resolve_assistant_profile_id(routing: ModelRoutingConfig, app_id: str, agent_id: int) -> str | None:
    """@brief 按「人物级覆盖 -> 应用级路由 -> 阶段默认」三级优先级解析个人助手模型档名称。

    @param routing 已校验的模型路由配置
    @param app_id 个人助手应用标识
    @param agent_id 人物编号
    @return 命中的模型档名称；未配置时返回 None
    """
    override = routing.agent_overrides.get(str(agent_id))
    if override is not None and override.assistant is not None:
        return override.assistant
    app_profile = routing.assistant_apps.get(app_id)
    if app_profile is not None:
        return app_profile
    return routing.assistant


def referenced_profile_ids(routing: ModelRoutingConfig) -> tuple[str, ...]:
    """@brief 按稳定顺序去重返回默认路由、个人助手应用路由与人物覆盖实际引用的全部模型档名称。

    @param routing 已校验的模型路由配置
    @return 去重后的模型档名称元组
    """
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
    """@brief 一次多数字人运行的时区、时间、唯一种子、节律与多维模型配置；结构版本为 6。"""

    #: 运行配置文件结构版本号。
    schema_version: Literal[6]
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
    #: 可选简短外部世界背景说明（仅传给后台 content_filter，数字人永远不可见）。
    world_context: Annotated[str, Field(pattern=r"\S", max_length=600)] | None = None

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
    """@brief 计算有效输出上限：服务端给出输出上限时取配置与服务端较小值，未给出时取配置值。

    @param configured 配置档声明的最大输出令牌数
    @param metadata 服务端核验的模型容量元数据
    @return 实际生效的最大输出令牌上限
    """
    if metadata.max_output_tokens is None:
        return configured
    return min(configured, metadata.max_output_tokens)
