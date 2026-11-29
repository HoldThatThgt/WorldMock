"""@brief 跨模块屏障只读模型基类与无栈挂起恢复载荷。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field

from worldmock.foundation.models import FrozenModel


class StateModel(FrozenModel):
    """@brief 跨模块屏障传递的不可变状态载荷基类。"""

    model_config = ConfigDict(arbitrary_types_allowed=True)


class SuspendedLoopState(StateModel):
    """@brief 保存于 AgentState.suspended_loop 的无栈挂起恢复凭证与沙盒延续状态。"""

    #: 挂起子会话种类判别标记：公共搜索或个人助手。
    kind: Literal["search", "assistant"]
    #: 发起本次挂起的主唤醒标识。
    wakeup_id: str = Field(min_length=1)
    #: 触发挂起的动作请求标识。
    action_id: str = Field(min_length=1)
    #: 挂起等待的副槽位活动标识。
    activity_id: str = Field(min_length=1)
    #: 等待配对 role="tool" 回复的工具调用标识。
    pending_tool_call_id: str = Field(min_length=1)
    #: 挂起前已消耗的主循环回合数。
    turn_used: int = Field(ge=0)
    #: 挂起前已执行的记忆检索次数。
    memory_search_count: int = Field(default=0, ge=0)
    #: 本次唤醒已受理的动作标识元组。
    accepted_action_ids: tuple[str, ...] = ()
    #: 待落盘的主观记忆快照元组。
    pending_memories: tuple[dict[str, Any], ...] = ()
    #: 已核验经历记录元组。
    verified_experiences: tuple[dict[str, Any], ...] = ()
    #: 本次唤醒内各工具本地拒绝计数映射。
    local_rejection_counts: dict[str, int] = Field(default_factory=dict)
    #: 唤醒初始观察事件标识。
    observation_event_id: str = Field(min_length=1)
    #: 观察分层内容摘要映射。
    observation_parts: dict[str, str] = Field(default_factory=dict)
    #: 进入挂起状态的世界时钟（UTC 纪元秒）。
    suspended_at: int = Field(ge=0)
