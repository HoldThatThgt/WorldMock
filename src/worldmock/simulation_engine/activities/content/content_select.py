"""@brief 合格内容筛选、钉住推送直通、预留排除与系列下一集共享只读模块。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import ceil
from zoneinfo import ZoneInfo

from worldmock.resource_engine.catalog.models import Catalog, Content, Location
from worldmock.simulation_engine.activities.lifecycle.sessions import current_session
from worldmock.simulation_engine.observation.wording.content_prerequisite import (
    content_units,
    prerequisite_unmet,
    unit_target_episode,
)
from worldmock.state.world.agent import AgentState
from worldmock.state.world.kinds import ActivityKind, ActivityStatus
from worldmock.state.world.world import WorldState


@dataclass(frozen=True)
class ContentRequest:
    """@brief 唯一人物点名的内容 app 与本次实际活动；地点内容由人物点名单元，不经这里挑选。"""

    #: 实际消费内容的人物。
    agent_id: int
    #: 已登记的内容 app 身份。
    app_id: str
    #: 判定内容前提所用的停留地点；人在路上时为空。
    stay_location_id: str | None
    #: 开始或接续的活动；生成推送时为空。
    activity_id: str | None = None
    #: 接续时刚完成的内容。
    previous_content_id: str | None = None


@dataclass(frozen=True)
class OpeningDuration:
    """@brief 内容 app 行时长的唯一判定结果：是否命中钉住推送，以及要写的秒数范围。"""

    #: 此刻打开会直接播放已知的钉住推送条目时为真，否则为假。
    known_first: bool
    #: known_first 为真时是该推送条目的余量（整秒向上取整）；否则是此刻全部合格内容全长的最小值（秒）。
    shortest: int
    #: known_first 为真时等于 shortest；否则是此刻全部合格内容全长的最大值（秒）。
    longest: int


def eligible_contents(catalog: Catalog, state: WorldState, request: ContentRequest) -> tuple[Content, ...]:
    """@brief 合格内容：按完整单元定代表并检验未耗尽及此刻前提，保留所有合格单元全部分集并按内容身份升序；不抽随机数。

    @param catalog 冻结环境目录。
    @param state 当前只读世界状态。
    @param request 人物、内容应用与停留地点请求。
    @return 按内容身份升序排列的全部合格内容条目元组。
    """
    stay = None if request.stay_location_id is None else catalog.locations[request.stay_location_id]
    moment = datetime.fromtimestamp(state.current_time, ZoneInfo(state.timezone))
    agent = state.agents[request.agent_id]
    contents = tuple(catalog.contents[key] for key in sorted(catalog.contents_by_app.get(request.app_id, ())))
    kept = []
    for unit in content_units(contents):
        item = unit_target_episode(unit, agent)
        if item is None:
            continue
        if not prerequisite_unmet(item, stay, moment):
            kept.extend(unit)
    return tuple(sorted(kept, key=lambda entry: entry.content_id))


def next_episode(
    catalog: Catalog,
    agent: AgentState,
    content: Content,
    rounds: int,
    stay_moment: tuple[Location | None, datetime],
) -> Content | None:
    """@brief 同一系列里接在这一集之后的下一集：集号更大且轮数低于 rounds，同时满足可重复与此刻前提时返回它。

    @param catalog 冻结环境目录。
    @param agent 目标人物状态。
    @param content 刚完成的当前内容条目。
    @param rounds 刚做完的这一集做完之后的完成轮数。
    @param stay_moment 本刻停留地点与本地时刻二元组，用于校验紧邻下集的地点、城市与时段前提。
    @return 满足条件的下一集内容条目，否则返回 None。
    """
    if content.series is None:
        return None
    candidates = [
        catalog.contents[key]
        for key in catalog.contents_by_series[content.series.title]
        if catalog.contents[key].series.episode > content.series.episode
        and _rounds(agent, catalog.contents[key]) < rounds
    ]
    if not candidates:
        return None
    candidate = candidates[0]
    if not candidate.repeatable and _rounds(agent, candidate) >= 1:
        return None
    stay, local_moment = stay_moment
    return None if prerequisite_unmet(candidate, stay, local_moment) else candidate


def opening_duration(catalog: Catalog, state: WorldState, request: ContentRequest) -> OpeningDuration | None:
    """@brief 内容 app 行的时长判定：仅命中钉住推送时置 known_first=True 并返回其余量，其余返回全部合格内容全长区间。

    @param catalog 冻结环境目录。
    @param state 当前只读世界状态。
    @param request 人物、内容应用与停留地点请求。
    @return 时长区间判定结果，无合格内容时返回 None。
    """
    contents = eligible_contents(catalog, state, request)
    if not contents:
        return None
    agent = state.agents[request.agent_id]
    pinned = pinned_push_content(contents, state, request)
    if pinned is not None:
        remaining = ceil(pinned[0].duration_seconds - _position(agent, pinned[0]))
        return OpeningDuration(True, remaining, remaining)
    durations = tuple(item.duration_seconds for item in contents)
    return OpeningDuration(False, min(durations), max(durations))


def pinned_push_content(
    contents: tuple[Content, ...],
    state: WorldState,
    request: ContentRequest,
) -> tuple[Content, str] | None:
    """@brief 此刻打开会钉住的推送内容：当前会话有未释放推送且所在单元代表集可推送时返回目标内容与推送标识。

    @param contents 这个 app 此刻的合格内容。
    @param state 当前只读世界状态。
    @param request 人物、内容应用与停留地点请求。
    @return (目标内容条目, 推送标识) 或 None。
    """
    session = current_session(state, request.agent_id)
    push = None if session is None else session.app_pushes.get(request.app_id)
    if push is None or push.status == "released":
        return None
    agent = state.agents[request.agent_id]
    for unit in content_units(contents):
        target = unit_target_episode(unit, agent)
        if target is None or not target.pushable:
            continue
        match = next((item for item in unit if item.content_id == push.content_id), None)
        if match is not None and match.pushable:
            return match, push.push_id
    return None


def reserved_content_ids(state: WorldState, request: ContentRequest) -> set[str]:
    """@brief 预留的内容身份集合：本人别的进行中或暂停的 interact 当前内容，以及当前会话所有未释放推送指向的内容。

    @param state 当前只读世界状态。
    @param request 人物、内容应用与可选排除活动请求。
    @return 当前处于预留状态的内容身份集合。
    """
    reserved = {
        activity.data["content_id"]
        for activity in state.activities.values()
        if activity.agent_id == request.agent_id
        and activity.activity_id != request.activity_id
        and activity.kind == ActivityKind.INTERACT
        and activity.status in {ActivityStatus.ACTIVE, ActivityStatus.PAUSED}
    }
    session = current_session(state, request.agent_id)
    if session is not None:
        reserved.update(push.content_id for push in session.app_pushes.values() if push.status != "released")
    return reserved


def interact_reserved_content_ids(state: WorldState, request: ContentRequest) -> set[str]:
    """@brief 主动打开内容应用时的预留排除集合：排除本人其他进行中或暂停 interact 及其他应用未释放推送，保留本应用推送。

    @param state 当前只读世界状态。
    @param request 人物、内容应用与可选排除活动请求。
    @return 主动打开该应用时应避让的预留内容身份集合。
    """
    reserved = {
        activity.data["content_id"]
        for activity in state.activities.values()
        if activity.agent_id == request.agent_id
        and activity.activity_id != request.activity_id
        and activity.kind == ActivityKind.INTERACT
        and activity.status in {ActivityStatus.ACTIVE, ActivityStatus.PAUSED}
    }
    session = current_session(state, request.agent_id)
    if session is not None:
        reserved.update(
            push.content_id
            for app_id, push in session.app_pushes.items()
            if app_id != request.app_id and push.status != "released"
        )
    return reserved


def representative(unit: tuple[Content, ...], agent: AgentState) -> Content:
    """@brief 系列代表为最小轮数中的最低集，独立内容只有自身。

    @param unit 单个内容单元的条目元组。
    @param agent 目标人物状态。
    @return 当前应展示的代表集条目。
    """
    return min(
        unit,
        key=lambda item: (
            _rounds(agent, item),
            0 if item.series is None else item.series.episode,
            item.content_id,
        ),
    )


def _rounds(agent: AgentState, item: Content) -> int:
    """@brief 尚无消费记录的内容处于零轮。"""
    progress = agent.content_progress.get(item.content_id)
    return 0 if progress is None else progress.completed_rounds


def _position(agent: AgentState, item: Content) -> float:
    """@brief 尚无消费记录的内容位置为零。"""
    progress = agent.content_progress.get(item.content_id)
    return 0.0 if progress is None else progress.position_seconds
