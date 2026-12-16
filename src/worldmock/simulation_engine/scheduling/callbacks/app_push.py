"""@brief 按此刻合格且显式 pushable 的内容消费过滤结果发出会话推送，并打开与释放它。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from worldmock.foundation.errors import IntegrityError, ProtocolError
from worldmock.recording_engine.events.models import EventDraft
from worldmock.resource_engine.catalog.models import Catalog
from worldmock.simulation_engine.actions.admission import present_location
from worldmock.simulation_engine.activities.content.content_select import (
    ContentRequest,
    eligible_contents,
    reserved_content_ids,
)
from worldmock.simulation_engine.activities.lifecycle.sessions import current_session
from worldmock.simulation_engine.observation.wording.content_prerequisite import (
    content_units,
    unit_target_episode,
)
from worldmock.state.decisions.content_filter import ContentFilterOutcome
from worldmock.state.planning.events import ScheduledEvent
from worldmock.state.world.agent import AppPush
from worldmock.state.world.world import WorldState

if TYPE_CHECKING:
    from worldmock.simulation_engine.world.context import EngineContext

_LOGGER = logging.getLogger(__name__)


def validate_app_pushes(state: WorldState, catalog: Catalog) -> None:
    """@brief 恢复核验 app、内容、绑定与推送资格，不读取退役动作；已送达的推送此刻不满足内容前提是合法状态。"""
    for session in state.sessions.values():
        for app_id, push in session.app_pushes.items():
            content = catalog.contents.get(push.content_id)
            if (app_id not in catalog.apps or content is None or app_id not in content.app_ids
                    or not content.pushable):
                _LOGGER.error("Runtime app push refers to an invalid app or content")
                raise IntegrityError("Runtime app push refers to an invalid app or content")


def issue_app_push(
    state: WorldState,
    event: ScheduledEvent,
    context: EngineContext,
) -> tuple[WorldState, dict, tuple[EventDraft, ...]]:
    """@brief 消费暂存的按需内容过滤结果并发出已审推送；空结果静默不推并保留过滤证据，缺失或越界 fail-closed。"""
    catalog = context.catalog
    session = current_session(state, event.agent_id)
    if session is None:
        _LOGGER.error("App push requires an active session")
        raise IntegrityError("App push requires an active session")
    staged = context.staged_content_filters.pop(f"push:{event.scheduled_id}", None)
    candidates = _push_candidates(state, catalog, event.agent_id)
    if not candidates:
        drafts = () if staged is None else tuple(staged.evidence_drafts)
        return state, {"kind": "app_push", "pushed": False, "session_id": session.session_id}, drafts
    if staged is None:
        _LOGGER.error("Missing staged content filter outcome for push %s", event.scheduled_id)
        raise ProtocolError(f"Missing staged content filter outcome for push {event.scheduled_id}")
    drafts = tuple(staged.evidence_drafts)
    if staged.mode == "empty" or not staged.selected_ids:
        return state, {"kind": "app_push", "pushed": False, "session_id": session.session_id}, drafts
    content = _verify_staged_push(staged, event, state, candidates)
    changed, data = _commit_app_push(state, catalog, session, event, (staged.app_id, content))
    return changed, data, drafts


def _commit_app_push(
    state: WorldState,
    catalog: Catalog,
    session: Any,
    event: ScheduledEvent,
    selected: tuple[str, Any],
) -> tuple[WorldState, dict]:
    """@brief 写入已通过 Fact Guard 核验的待打开推送并构造 app_push 事件载荷。"""
    app_id, content = selected
    push = AppPush(
        push_id=f"{event.scheduled_id}:{app_id}:{content.content_id}",
        content_id=content.content_id,
        issued_at=event.due_at,
        status="pending",
    )
    changed_session = session.model_copy(update={"app_pushes": {**session.app_pushes, app_id: push}})
    changed = state.model_copy(
        update={"sessions": {**state.sessions, session.session_id: changed_session}}, deep=True,
    )
    data = {
        "kind": "app_push",
        "push_id": push.push_id,
        "app_id": app_id,
        "app": catalog.apps[app_id].name,
        "content_id": content.content_id,
        "title": content.title,
        "summary": content.summary,
        "session_id": session.session_id,
        "issued_at": push.issued_at,
    }
    return changed, data


def _verify_staged_push(
    staged: ContentFilterOutcome,
    event: ScheduledEvent,
    state: WorldState,
    candidates: dict[str, tuple],
) -> Any:
    """@brief 主线程 Fact Guard 二次核验推送过滤结果：验证通道、模式、目标应用与未预留可推送代表集归属。"""
    if staged.channel != "app_push" or staged.agent_id != event.agent_id or staged.mode != "push":
        _LOGGER.error("Staged push filter outcome metadata mismatch for %s", event.scheduled_id)
        raise ProtocolError("Staged push filter outcome metadata mismatch")
    if len(staged.selected_ids) != 1 or staged.app_id not in candidates:
        _LOGGER.error("Staged push filter outcome app or selection count invalid for %s", event.scheduled_id)
        raise ProtocolError("Staged push filter outcome app or selection count is invalid")
    agent = state.agents[event.agent_id]
    stay = present_location(state, event.agent_id)
    reserved = reserved_content_ids(state, ContentRequest(event.agent_id, staged.app_id, stay))
    reps = {
        target.content_id: target
        for unit in content_units(candidates[staged.app_id])
        if (target := unit_target_episode(unit, agent)) is not None
        and target.pushable
        and target.content_id not in reserved
    }
    selected_id = staged.selected_ids[0]
    if selected_id not in reps:
        _LOGGER.error("Fact guard rejected ineligible push content id %s for %s", selected_id, event.scheduled_id)
        raise ProtocolError("Fact guard rejected ineligible push content id")
    return reps[selected_id]


def _push_candidates(state: WorldState, catalog: Catalog, agent_id: int) -> dict[str, tuple]:
    """@brief 每个会话每个 app 至多一条；按完整单元代表集验证 pushable、未预留与前提，人在路上不推带地点前提内容。"""
    session = current_session(state, agent_id)
    if session is None:
        return {}
    stay, candidates = present_location(state, agent_id), {}
    agent = state.agents[agent_id]
    for app_id in sorted(catalog.apps):
        if app_id in session.app_pushes:
            continue
        request = ContentRequest(agent_id, app_id, stay)
        eligible = eligible_contents(catalog, state, request)
        reserved = reserved_content_ids(state, request)
        pushed = []
        for unit in content_units(eligible):
            target = unit_target_episode(unit, agent)
            if target is not None and target.pushable and target.content_id not in reserved:
                pushed.extend(unit)
        if pushed:
            candidates[app_id] = tuple(sorted(pushed, key=lambda item: item.content_id))
    return candidates


def open_app_push(
    state: WorldState,
    agent_id: int,
    app_id: str,
    content_id: str,
) -> tuple[WorldState, AppPush | None]:
    """@brief 只有首次受理该 app 且真实取到钉住内容才打开推送。"""
    session = current_session(state, agent_id)
    push = None if session is None else session.app_pushes.get(app_id)
    if push is None or push.status == "released" or push.content_id != content_id:
        return state, None
    if push.status == "opened":
        return state, push
    opened = push.model_copy(update={"status": "opened"})
    changed_session = session.model_copy(update={"app_pushes": {**session.app_pushes, app_id: opened}})
    changed = state.model_copy(
        update={"sessions": {**state.sessions, session.session_id: changed_session}}, deep=True,
    )
    return changed, opened


def release_app_pushes(state: WorldState, agent_id: int, content_id: str) -> WorldState:
    """@brief 真实内容完成释放当前会话指向它的全部推送。"""
    session = current_session(state, agent_id)
    if session is None:
        return state
    pushes = {
        app_id: (push.model_copy(update={"status": "released"}) if push.content_id == content_id else push)
        for app_id, push in session.app_pushes.items()
    }
    changed = session.model_copy(update={"app_pushes": pushes})
    return state.model_copy(update={"sessions": {**state.sessions, session.session_id: changed}}, deep=True)
