"""@brief 按需内容过滤与重抽子系统的跨层不可变载荷定义（纯 FOUNDATION，不依赖引擎或智能体）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from worldmock.foundation.models import FrozenModel

__all__ = [
    "ContentFilterCandidate",
    "ContentFilterOutcome",
    "ContentFilterTaskSpec",
]


class ContentFilterCandidate(FrozenModel):
    """@brief 单条进入按需内容过滤批次的候选内容精简视图。"""

    #: 候选内容唯一标识。
    content_id: str
    #: 候选内容展示标题。
    title: str
    #: 候选内容摘要文本。
    summary: str
    #: 候选内容计划持续秒数。
    duration_seconds: int
    #: 该人物历史已完成消费轮数。
    completed_rounds: int
    #: 该人物当前已播放位置秒数。
    position_seconds: float
    #: 所属系列标题；独立内容为 None。
    series_title: str | None = None
    #: 所属系列集号；独立内容为 None。
    series_episode: int | None = None
    #: 是否允许重复消费。
    repeatable: bool = True


class ContentFilterTaskSpec(FrozenModel):
    """@brief 由模拟引擎构造、交由后台轻量内容过滤运行器并发执行的只读任务规格。"""

    #: 任务唯一键（"interact:<action_id>" 或 "push:<scheduled_id>"）。
    task_key: str
    #: 触发通道类型：到期应用推送或主动打开内容应用。
    channel: Literal["app_push", "interact"]
    #: 目标人物编号。
    agent_id: int
    #: 目标内容应用标识。
    app_id: str
    #: 目标内容应用展示名称。
    app_name: str
    #: 目标事件发生时刻（UTC 纪元秒）。
    occurred_at: int
    #: 目标时刻的场景本地日期（YYYY-MM-DD）。
    local_date: str
    #: 目标时刻的场景本地钟点（HH:MM）。
    local_clock: str
    #: 目标时刻停留地点显示名称；在途时为 None。
    location_name: str | None = None
    #: 目标时刻是否处于出行在途状态。
    in_transit: bool = False
    #: 关联唤醒标识；interact 为唤醒 ID，app_push 为 None。
    wakeup_id: str | None = None
    #: 关联动作标识；interact 为动作 ID，app_push 为 None。
    action_id: str | None = None
    #: 关联排期事件标识；app_push 为排期 ID，interact 为 None。
    scheduled_id: str | None = None
    #: 主动打开内容应用时的可选意图短语；推送或随便浏览为 None。
    intent: str | None = None
    #: 人物当轮提交动作时的可选自述正文。
    self_note: str | None = None
    #: 精简人物画像字典（固定七键，不含物理超参或内部身份）。
    persona_brief: dict[str, Any]
    #: 开跑前已经发生的客观既往事实元组。
    prior_facts: tuple[str, ...] = ()
    #: 截至目标时刻的近期已提交记忆摘要元组。
    recent_memory: tuple[str, ...] = ()
    #: 可选简短外部世界背景说明（数字人不可见）。
    world_context: str | None = None
    #: 确定性粗召回切分出的互不相交候选批次元组。
    candidate_batches: tuple[tuple[ContentFilterCandidate, ...], ...]


class ContentFilterOutcome(FrozenModel):
    """@brief 内容过滤运行器返回并暂存至引擎待主线程核验提交的筛选结论与证据草稿。"""

    #: 对应的内容过滤任务唯一键。
    task_key: str
    #: 对应的触发通道类型。
    channel: Literal["app_push", "interact"]
    #: 目标人物编号。
    agent_id: int
    #: 目标内容应用标识。
    app_id: str
    #: 本次筛选的模式结论：推送单条、单次打开、顺播短队列或空结果。
    mode: Literal["push", "single", "browse", "empty"]
    #: 按播放顺序排列的已审真实 content_id 元组。
    selected_ids: tuple[str, ...] = ()
    #: 筛选或淘汰的简短中文说明。
    reason: str
    #: 命中的候选批次下标（从 0 开始）。
    batch_index: int = Field(ge=0)
    #: 本次过滤及重抽收集的模型交互证据草稿元组（保持 Any 以免依赖 recording_engine）。
    evidence_drafts: tuple[Any, ...] = ()
