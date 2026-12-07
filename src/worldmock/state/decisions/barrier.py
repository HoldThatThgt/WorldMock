"""@brief 全球时钟屏障、人物沙盒、搜索子会话、个人助手子会话与有序提交器之间的冻结边界模型。"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import Field, StrictInt, model_validator

from worldmock.exchange_engine.definitions.constants import WEATHER_MAX_TEMP_C, WEATHER_MIN_TEMP_C

from worldmock.state.decisions.assistant_thread import (
    MAX_ASSISTANT_THREAD_TURNS,
    AssistantThreadState,
    AssistantTurnRecord,
)
from worldmock.state.decisions.day_session import DaySessionState
from worldmock.state.decisions.suspended import StateModel, SuspendedLoopState
from worldmock.state.logging import _LOGGER
from worldmock.state.world.world import WorldState

if TYPE_CHECKING:
    from worldmock.recording_engine.events.memory_evidence import MemoryUpdateEvidence
    from worldmock.recording_engine.events.models import EventDraft
else:
    EventDraft = Any
    MemoryUpdateEvidence = Any

__all__ = [
    "AgentWakeupInput",
    "AssistantCommitReceipt",
    "AssistantSessionOutcome",
    "AssistantTaskSpec",
    "AssistantThreadState",
    "AssistantTurnRecord",
    "BarrierCommitReceipt",
    "DaySessionState",
    "MAX_ASSISTANT_THREAD_TURNS",
    "SandboxOutcome",
    "SearchCommitReceipt",
    "SearchSessionOutcome",
    "SearchTaskSpec",
    "StateModel",
    "SuspendedLoopState",
    "ToolDispatchResult",
]


class AgentWakeupInput(StateModel):
    """@brief prepare_barrier 生成的只读唤醒快照，传入并发人物唤醒协程。"""

    #: 本次唤醒唯一标识（挂起恢复时沿用原唤醒标识）。
    wakeup_id: str = Field(min_length=1)
    #: 所属运行标识。
    run_id: str = Field(min_length=1)
    #: 人物编号。
    agent_id: int = Field(gt=0)
    #: 本次唤醒观察时刻（UTC 纪元秒）。
    observed_at: int = Field(ge=0)
    #: 本次唤醒场景本地日期（YYYY-MM-DD）。
    local_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    #: 观察对应的世界状态版本号。
    world_state_version: int = Field(ge=0)
    #: 唤醒模式：常规唤醒、搜索挂起恢复或个人助手挂起恢复。
    mode: Literal["regular", "resume_search", "resume_assistant"]
    #: 完整观察字典。
    observation: dict[str, Any]
    #: 观察分层摘要映射。
    observation_parts: dict[str, str] = Field(default_factory=dict)
    #: 本次唤醒起始动作序号。
    action_seq_start: int = Field(ge=0)
    #: 当日连续日会话状态。
    day_session: DaySessionState | None = None
    #: 跨边界环境差量载荷。
    boundary_delta_payload: dict[str, Any] | None = None
    #: 当日已结算事件列表。
    settled_day_events: tuple[dict[str, Any], ...] = ()
    #: 挂起循环恢复状态。
    suspended_loop: SuspendedLoopState | None = None
    #: 搜索或个人助手挂起恢复时回填的配对工具结果载荷。
    resume_result_payload: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_resume_state(self) -> AgentWakeupInput:
        """@brief 核验唤醒模式与挂起循环种类及恢复结果载荷严格匹配。"""
        if self.mode == "regular":
            if self.resume_result_payload is not None:
                _LOGGER.error("regular wakeup %s must not carry resume_result_payload", self.wakeup_id)
                raise ValueError("regular wakeup must not carry resume_result_payload")
            return self
        expected_kind = "search" if self.mode == "resume_search" else "assistant"
        if self.suspended_loop is None:
            _LOGGER.error("%s wakeup %s lacks suspended_loop", self.mode, self.wakeup_id)
            raise ValueError(f"{self.mode} wakeup requires suspended_loop")
        if self.suspended_loop.kind != expected_kind:
            _LOGGER.error(
                "%s wakeup %s disagrees with suspended_loop.kind %r",
                self.mode,
                self.wakeup_id,
                self.suspended_loop.kind,
            )
            raise ValueError(f"{self.mode} wakeup requires {expected_kind} suspended_loop")
        return self


class ToolDispatchResult(StateModel):
    """@brief AgentSandbox.dispatch_world_tool 返回给 AgentLoop 的工具即时结果。"""

    #: 请求是否被模拟引擎受理。
    accepted: bool
    #: 是否触发当前唤醒循环边界退出。
    terminal_exit: bool
    #: 是否进入子会话无栈挂起等待。
    suspended: bool
    #: 回传给模型的 role="tool" 消息 JSON 字典。
    tool_message_payload: dict[str, Any]
    #: 待落盘的主观记忆快照元组。
    pending_memories: tuple[dict[str, Any], ...] = ()
    #: 受理启动或关联的活动标识。
    activity_id: str | None = Field(default=None, min_length=1)


class SandboxOutcome(StateModel):
    """@brief 人物唤醒完成或挂起后交由 BarrierMerger 核验与合并的完整输出。"""

    #: 唤醒唯一标识。
    wakeup_id: str = Field(min_length=1)
    #: 人物编号。
    agent_id: int = Field(gt=0)
    #: 唤醒结束状态：正常结束或挂起等待。
    status: Literal["completed", "suspended"]
    #: 沙盒推演后的候选世界状态。
    state: WorldState
    #: 更新后的当日连续日会话状态。
    day_session: DaySessionState
    #: 本次唤醒发生的上下文压缩记录元组。
    compaction_records: tuple[dict[str, Any], ...] = ()
    #: 沙盒内产生的事件草稿元组。
    evidence_drafts: tuple[EventDraft, ...] = ()
    #: 观察分层摘要映射。
    observation_parts: dict[str, str] = Field(default_factory=dict)
    #: 已受理的动作标识元组。
    accepted_action_ids: tuple[str, ...] = ()
    #: 待落盘的主观记忆快照元组。
    pending_memories: tuple[dict[str, Any], ...] = ()
    #: 已核验经历元组。
    verified_experiences: tuple[dict[str, Any], ...] = ()
    #: 初始观察事件标识。
    observation_event_id: str = Field(min_length=1)
    #: 初始观察载荷。
    observation_payload: dict[str, Any] = Field(default_factory=dict)
    #: 记忆落盘证据。
    memory_evidence: MemoryUpdateEvidence | None = None
    #: 动作操作序列。
    action_operations: tuple[dict[str, Any], ...] = ()


class SearchTaskSpec(StateModel):
    """@brief due_searches 生成的只读搜索子任务上下文。"""

    #: 发起搜索的动作请求标识。
    action_id: str = Field(min_length=1)
    #: 人物编号。
    agent_id: int = Field(gt=0)
    #: 搜索活动标识。
    activity_id: str = Field(min_length=1)
    #: 发起搜索的原唤醒标识。
    origin_wakeup_id: str = Field(min_length=1)
    #: 搜索查询意图文本。
    query: str = Field(min_length=1)
    #: 偏好应用原文。
    prefer: str | None = None
    #: 限定检索的应用标识。
    scoped_app_id: str | None = None
    #: 当前停留地点标识。
    current_location_id: str = Field(min_length=1)
    #: 当前停留地点显示名称。
    location_name: str = Field(min_length=1)
    #: 打开搜索时的本地钟点文本。
    opened_at_clock: str = Field(min_length=1)
    #: 本地日期（YYYY-MM-DD）。
    local_date: str = Field(min_length=1)
    #: 当前城市中文天气标签。
    weather_label: str = Field(min_length=1)
    #: 当前城市四舍五入后的整数摄氏气温。
    temperature_c: StrictInt = Field(ge=int(WEATHER_MIN_TEMP_C), le=int(WEATHER_MAX_TEMP_C))
    #: 可下单应用显示名称元组。
    open_apps: tuple[str, ...] = ()
    #: 商品品类中文名到商品数量的概览映射。
    category_overview: dict[str, int] = Field(default_factory=dict)
    #: 搜索子会话最大模型回合预算。
    turn_budget: int = Field(ge=1)


class SearchSessionOutcome(StateModel):
    """@brief SearchSessionRunner 返回的纯 ID 列表、说明与内部模型交互草稿。"""

    #: 动作请求标识。
    action_id: str = Field(min_length=1)
    #: 人物编号。
    agent_id: int = Field(gt=0)
    #: 搜索活动标识。
    activity_id: str = Field(min_length=1)
    #: 入选商品标识元组。
    goods_ids: tuple[str, ...] = ()
    #: 入选地点标识元组。
    place_ids: tuple[str, ...] = ()
    #: 搜索结果简要说明。
    summary: str = Field(min_length=1)
    #: 子会话模型调用证据草稿元组。
    evidence_drafts: tuple[EventDraft, ...] = ()


class SearchCommitReceipt(StateModel):
    """@brief complete_searches 的原子提交回执。"""

    #: 本次完成结算的搜索活动数量。
    completed_count: int = Field(ge=0)
    #: 已完成搜索活动标识元组。
    activity_ids: tuple[str, ...] = ()
    #: 提交后的最新事件序号。
    event_seq_last: int = Field(ge=0)


class AssistantTaskSpec(StateModel):
    """@brief due_assistants 生成的只读个人助手子会话任务规格与轻量处境快照。"""

    #: 发起咨询的动作请求标识（内部调度字段）。
    action_id: str = Field(min_length=1)
    #: 人物编号（内部调度字段）。
    agent_id: int = Field(gt=0)
    #: 个人助手活动标识（内部调度字段）。
    activity_id: str = Field(min_length=1)
    #: 发起咨询的原唤醒标识（内部调度字段）。
    origin_wakeup_id: str = Field(min_length=1)
    #: 个人助手应用标识（内部模型路由字段，不直接拼入提示词根对象）。
    app_id: str = Field(min_length=1)
    #: 当前个人助手会话标识（内部调度字段）。
    thread_id: str = Field(min_length=1)
    #: 目录与报价锚定地点标识：停留时为当前地点，在途时为此行目的地地点。
    anchor_location_id: str = Field(min_length=1)
    #: 数字人此刻是否处于出行在途状态。
    in_transit: bool
    #: 当前打开的个人助手应用显示名称。
    app_name: str = Field(min_length=1)
    #: 当前对话轮次序号（从 1 开始）。
    thread_turn: int = Field(ge=1)
    #: 本次提问是否开启了全新会话。
    new_chat: bool
    #: 个人助手子会话最大可用模型回合数。
    turn_budget: int = Field(ge=1)
    #: 延续对话时滑窗内历史问答公开记录元组。
    prior_turns: tuple[dict[str, Any], ...] = ()
    #: 渲染后的人设卡片摘要文本。
    persona_summary: str = Field(min_length=1)
    #: 脱敏后的即时环境、位置或在途行程、班次、体感分级与可读余额快照。
    environment_snapshot: dict[str, Any]
    #: 脱敏后的进行中与暂停活动、当日计划、个人事务与在途订单概览。
    todo_snapshot: dict[str, Any]
    #: 目录中全部可下单应用显示名称元组。
    open_apps: tuple[str, ...] = ()
    #: 各商品品类中文名到商品总数的映射。
    category_overview: dict[str, int] = Field(default_factory=dict)
    #: 数字人本次发来的提问或追问原文。
    prompt: str = Field(min_length=1)


class AssistantSessionOutcome(StateModel):
    """@brief AssistantSessionRunner 返回的自然语言解答、核验引用标识与模型调用证据草稿。"""

    #: 发起咨询的动作请求标识。
    action_id: str = Field(min_length=1)
    #: 人物编号。
    agent_id: int = Field(gt=0)
    #: 个人助手活动标识。
    activity_id: str = Field(min_length=1)
    #: 个人助手自然语言参谋解答正文。
    reply: str = Field(min_length=1)
    #: 经循环内事实守卫核验的推荐商品标识元组。
    referenced_goods_ids: tuple[str, ...] = ()
    #: 经循环内事实守卫核验的推荐地点标识元组。
    referenced_place_ids: tuple[str, ...] = ()
    #: 子会话内部模型请求与响应证据草稿元组。
    evidence_drafts: tuple[EventDraft, ...] = ()


class AssistantCommitReceipt(StateModel):
    """@brief complete_assistants 的原子提交回执。"""

    #: 本次完成结算的个人助手活动数量。
    completed_count: int = Field(ge=0)
    #: 已完成个人助手活动标识元组。
    activity_ids: tuple[str, ...] = ()
    #: 提交后的最新事件序号。
    event_seq_last: int = Field(ge=0)


class BarrierCommitReceipt(StateModel):
    """@brief commit_barrier 的原子提交回执。"""

    #: 本轮屏障成功提交的人物编号元组。
    committed_agent_ids: tuple[int, ...] = ()
    #: 因资源冲突重排的人物编号元组。
    conflict_requeued_agent_ids: tuple[int, ...] = ()
    #: 提交后的最新世界状态版本号。
    world_state_version: int = Field(ge=0)
    #: 提交后的最新事件序号。
    event_seq_last: int = Field(ge=0)
